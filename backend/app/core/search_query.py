"""Smart search query parsing for articles (terms + Dutch dates/months)."""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date

from sqlalchemy import and_, or_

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

DMY_RE = re.compile(r"\b(\d{1,2})-(\d{1,2})-(\d{4})\b")
YMD_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
MONTH_YEAR_RE = re.compile(
    r"\b(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\s+(\d{4})\b",
    re.I,
)


@dataclass
class ParsedQuery:
    terms: list[str]
    date_from: date | None = None
    date_to: date | None = None


def parse_query(raw: str) -> ParsedQuery:
    text = (raw or "").strip()
    date_from: date | None = None
    date_to: date | None = None

    match = DMY_RE.search(text)
    if match:
        day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
        try:
            picked = date(year, month, day)
            date_from = date_to = picked
            text = (text[: match.start()] + " " + text[match.end() :]).strip()
        except ValueError:
            pass

    if date_from is None:
        match = YMD_RE.search(text)
        if match:
            year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
            try:
                picked = date(year, month, day)
                date_from = date_to = picked
                text = (text[: match.start()] + " " + text[match.end() :]).strip()
            except ValueError:
                pass

    if date_from is None:
        match = MONTH_YEAR_RE.search(text)
        if match:
            month = MONTHS[match.group(1).lower()]
            year = int(match.group(2))
            if 1970 <= year <= 2100:
                date_from = date(year, month, 1)
                date_to = date(year, month, monthrange(year, month)[1])
                text = (text[: match.start()] + " " + text[match.end() :]).strip()

    terms = [part for part in text.split() if part][:8]
    return ParsedQuery(terms=terms, date_from=date_from, date_to=date_to)


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def query_clauses(parsed: ParsedQuery, *, text_columns: list, date_column=None) -> list:
    clauses = []
    for term in parsed.terms:
        pattern = f"%{_escape_like(term)}%"
        clauses.append(or_(*[col.ilike(pattern, escape="\\") for col in text_columns]))
    if date_column is not None and parsed.date_from is not None and parsed.date_to is not None:
        clauses.append(and_(date_column >= parsed.date_from, date_column <= parsed.date_to))
    return clauses
