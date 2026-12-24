"""Smart search query parsing for articles: words, phrases, exclusions and Dutch dates.

Supported (case-insensitive, at most one date expression per query):

- words: ``brug amsterdam`` (every word must occur in title, intro, krant, sectie or auteur)
- phrases: ``"code oranje"`` (the words together, in this order)
- exclusions: ``-voetbal`` or ``-"code oranje"`` (none of the columns may contain it)
- dates: ``23-12-2026``, ``23/12/2026``, ``2026-12-23``, ``23 december``, ``23 dec 2026``,
  ``december 2026``, ``vandaag``, ``gisteren``, ``eergisteren``, ``deze week``, ``vorige week``,
  ``deze maand`` and ``vorige maand``. A day and month without a year mean the most recent such
  day (never in the future). Dates are days in Dutch time (Europe/Amsterdam), so an article
  published at 00:30 on 23 December counts for 23 December even though that is 22 December
  in UTC. Put a date word in quotes (``"vandaag"``) to search for the word itself.
"""

import re
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, not_, or_

LOCAL_TZ = ZoneInfo("Europe/Amsterdam")
MAX_TERMS = 8

MONTHS = {
    "jan": 1,
    "januari": 1,
    "feb": 2,
    "februari": 2,
    "mrt": 3,
    "maart": 3,
    "apr": 4,
    "april": 4,
    "mei": 5,
    "jun": 6,
    "juni": 6,
    "jul": 7,
    "juli": 7,
    "aug": 8,
    "augustus": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "okt": 10,
    "oktober": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_MONTH_NAMES = "|".join(sorted(MONTHS, key=len, reverse=True))

QUOTED_RE = re.compile(r'(?<!\S)(-?)"([^"]*)"')
DMY_RE = re.compile(r"(?<![\w-])(\d{1,2})[-/](\d{1,2})[-/](\d{4})(?![\w-])")
YMD_RE = re.compile(r"(?<![\w-])(\d{4})-(\d{1,2})-(\d{1,2})(?![\w-])")
DAY_MONTH_RE = re.compile(
    r"(?<![\w-])(\d{1,2})\s+(" + _MONTH_NAMES + r")\.?(?:\s+(\d{4}))?(?!\w)", re.I
)
MONTH_YEAR_RE = re.compile(r"(?<![\w-])(" + _MONTH_NAMES + r")\.?\s+(\d{4})(?!\w)", re.I)
RELATIVE_RE = re.compile(
    r"(?<![\w-])(vandaag|eergisteren|gisteren|(?:deze|vorige)\s+(?:week|maand))(?!\w)", re.I
)


@dataclass
class ParsedQuery:
    terms: list[str]
    date_from: date | None = None
    date_to: date | None = None
    excluded: list[str] = field(default_factory=list)
    # Words or phrases beyond MAX_TERMS that were left out (shown to the reader, not silent).
    dropped: int = 0


def local_today() -> date:
    return datetime.now(LOCAL_TZ).date()


def _valid_year(year: int) -> bool:
    return 1970 <= year <= 2100


def _cut(text: str, match: re.Match) -> str:
    return f"{text[: match.start()]} {text[match.end() :]}"


def _relative(word: str, today: date) -> tuple[date, date]:
    word = " ".join(word.lower().split())
    if word == "vandaag":
        return today, today
    if word == "gisteren":
        day = today - timedelta(days=1)
        return day, day
    if word == "eergisteren":
        day = today - timedelta(days=2)
        return day, day
    monday = today - timedelta(days=today.weekday())
    if word == "deze week":
        return monday, today
    if word == "vorige week":
        return monday - timedelta(days=7), monday - timedelta(days=1)
    first = today.replace(day=1)
    if word == "deze maand":
        return first, today
    # vorige maand
    last = first - timedelta(days=1)
    return last.replace(day=1), last


def _find_date(text: str, today: date) -> tuple[date | None, date | None, str]:
    """The first date expression in ``text`` as a range, and the text without it."""
    for pattern, order in ((DMY_RE, "dmy"), (YMD_RE, "ymd")):
        match = pattern.search(text)
        if not match:
            continue
        numbers = [int(value) for value in match.groups()]
        day, month, year = numbers if order == "dmy" else numbers[::-1]
        try:
            picked = date(year, month, day)
        except ValueError:
            continue
        if _valid_year(year):
            return picked, picked, _cut(text, match)

    invalid_month_starts = set()
    for day_month in DAY_MONTH_RE.finditer(text):
        day, month = int(day_month.group(1)), MONTHS[day_month.group(2).lower()]
        explicit_year = day_month.group(3)
        if explicit_year:
            year = int(explicit_year)
            if _valid_year(year) and 1 <= day <= monthrange(year, month)[1]:
                picked = date(year, month, day)
                return picked, picked, _cut(text, day_month)
            invalid_month_starts.add(day_month.start(2))
        elif 1 <= day <= monthrange(2000, month)[1]:  # maximum in a leap year
            latest = today.year - int((month, day) > (today.month, today.day))
            for year in range(min(latest, 2100), 1969, -1):
                if day <= monthrange(year, month)[1]:
                    picked = date(year, month, day)
                    return picked, picked, _cut(text, day_month)

    for match in MONTH_YEAR_RE.finditer(text):
        if match.start() in invalid_month_starts:
            continue  # leave an invalid full date as search terms
        month, year = MONTHS[match.group(1).lower()], int(match.group(2))
        if _valid_year(year):
            first = date(year, month, 1)
            last = date(year, month, monthrange(year, month)[1])
            return first, last, _cut(text, match)

    match = RELATIVE_RE.search(text)
    if match:
        first, last = _relative(match.group(1), today)
        return first, last, _cut(text, match)
    return None, None, text


def parse_query(raw: str, today: date | None = None) -> ParsedQuery:
    today = today or local_today()
    text = (raw or "").strip()
    terms: list[str] = []
    excluded: list[str] = []

    # Quoted phrases first, so a date or minus sign inside quotes stays literal text.
    def keep(match: re.Match) -> str:
        phrase = " ".join(match.group(2).split())
        if phrase:
            (excluded if match.group(1) else terms).append(phrase)
        return " "

    text = QUOTED_RE.sub(keep, text)
    date_from, date_to, text = _find_date(text, today)

    for word in text.replace('"', " ").split():
        if word.startswith("-") and len(word) > 1 and not word[1:].startswith("-"):
            excluded.append(word[1:])
        elif word.strip("-"):
            terms.append(word)
    return ParsedQuery(
        terms=terms[:MAX_TERMS],
        date_from=date_from,
        date_to=date_to,
        excluded=excluded[:MAX_TERMS],
        dropped=max(0, len(terms) - MAX_TERMS) + max(0, len(excluded) - MAX_TERMS),
    )


def search_note(text: str) -> str | None:
    """A short note when part of a search was ignored, so the limit is never silent."""
    dropped = parse_query(text).dropped if text and text.strip() else 0
    if not dropped:
        return None
    words = "zoekwoord" if dropped == 1 else "zoekwoorden"
    return f"Alleen de eerste {MAX_TERMS} woorden tellen mee; {dropped} {words} genegeerd."


def day_bounds(first: date, last: date) -> tuple[datetime, datetime]:
    """UTC bounds [start, end) for whole days ``first`` to ``last`` in Dutch time."""
    start = datetime.combine(first, time.min, tzinfo=LOCAL_TZ)
    end = datetime.combine(last + timedelta(days=1), time.min, tzinfo=LOCAL_TZ)
    return start.astimezone(UTC), end.astimezone(UTC)


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def query_clauses(
    parsed: ParsedQuery, *, text_columns: list, date_column=None, datetime_column=None
) -> list:
    """SQL filters for a parsed query.

    ``datetime_column`` (a timezone-aware timestamp) filters on whole days in Dutch time and is
    preferred; ``date_column`` (an already cast date) is kept for callers that need it.
    """
    clauses = []
    for term in parsed.terms:
        pattern = f"%{_escape_like(term)}%"
        clauses.append(or_(*[col.ilike(pattern, escape="\\") for col in text_columns]))
    for term in parsed.excluded:
        pattern = f"%{_escape_like(term)}%"
        clauses.append(
            and_(
                *[or_(col.is_(None), not_(col.ilike(pattern, escape="\\"))) for col in text_columns]
            )
        )
    if parsed.date_from is not None and parsed.date_to is not None:
        if datetime_column is not None:
            start, end = day_bounds(parsed.date_from, parsed.date_to)
            clauses.append(and_(datetime_column >= start, datetime_column < end))
        elif date_column is not None:
            clauses.append(and_(date_column >= parsed.date_from, date_column <= parsed.date_to))
    return clauses
