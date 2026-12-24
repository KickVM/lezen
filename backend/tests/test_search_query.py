"""Slim zoeken: woorden, zinnen, uitsluiten en Nederlandse datums (Europe/Amsterdam)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.database import SessionLocal
from app.core.search_query import day_bounds, parse_query, search_note
from app.reading.models import ReadingArticle

OWNER = "test-owner"
# Woensdag 23 december 2026.
TODAY = date(2026, 12, 23)


def parsed(raw):
    result = parse_query(raw, today=TODAY)
    return result.terms, result.excluded, result.date_from, result.date_to


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("brug amsterdam", (["brug", "amsterdam"], [], None, None)),
        ("", ([], [], None, None)),
        ("23-12-2026", ([], [], TODAY, TODAY)),
        ("23/12/2026 brug", (["brug"], [], TODAY, TODAY)),
        ("2026-12-23", ([], [], TODAY, TODAY)),
        ("31-02-2026 brug", (["31-02-2026", "brug"], [], None, None)),
        ("nov 2026", ([], [], date(2026, 11, 1), date(2026, 11, 30))),
        ("februari 2028", ([], [], date(2028, 2, 1), date(2028, 2, 29))),
        ("23 december", ([], [], TODAY, TODAY)),
        ("23 Dec. 2025 storm", (["storm"], [], date(2025, 12, 23), date(2025, 12, 23))),
        # Een dag zonder jaar is nooit in de toekomst: 24 december is vorig jaar.
        ("24 december", ([], [], date(2025, 12, 24), date(2025, 12, 24))),
        ("30 februari", (["30", "februari"], [], None, None)),
        ("29 februari", ([], [], date(2024, 2, 29), date(2024, 2, 29))),
        ("31 februari 2026 brug", (["31", "februari", "2026", "brug"], [], None, None)),
        ("29 februari 2026 maart 2026",
         (["29", "februari", "2026"], [], date(2026, 3, 1), date(2026, 3, 31))),
        ("vandaag", ([], [], TODAY, TODAY)),
        ("Gisteren kabinet", (["kabinet"], [], date(2026, 12, 22), date(2026, 12, 22))),
        ("eergisteren", ([], [], date(2026, 12, 21), date(2026, 12, 21))),
        ("deze week", ([], [], date(2026, 12, 21), TODAY)),
        ("vorige  week", ([], [], date(2026, 12, 14), date(2026, 12, 20))),
        ("deze maand", ([], [], date(2026, 12, 1), TODAY)),
        ("vorige maand", ([], [], date(2026, 11, 1), date(2026, 11, 30))),
        ('"code oranje" storm', (["code oranje", "storm"], [], None, None)),
        ("storm -voetbal", (["storm"], ["voetbal"], None, None)),
        ('storm -"code rood"', (["storm"], ["code rood"], None, None)),
        # Tussen aanhalingstekens blijft een datumwoord gewone tekst.
        ('"vandaag" show', (["vandaag", "show"], [], None, None)),
        # Een los streepje of dubbel minteken is geen uitsluiting.
        ("noord - zuid --x", (["noord", "zuid", "--x"], [], None, None)),
        ('onaf"gesloten', (["onaf", "gesloten"], [], None, None)),
        ("week-end vandaagse", (["week-end", "vandaagse"], [], None, None)),
    ],
)
def test_parse_query(raw, expected):
    assert parsed(raw) == expected


def test_parse_query_limits_terms():
    result = parse_query(
        " ".join(f"w{i}" for i in range(20)) + " " + " ".join(f"-x{i}" for i in range(20)),
        today=TODAY,
    )
    assert len(result.terms) == 8 and len(result.excluded) == 8


def test_leap_day_without_year_before_the_leap_day_in_current_year():
    result = parse_query("29 februari", today=date(2028, 2, 28))
    assert result.date_from == result.date_to == date(2024, 2, 29)


def test_vorige_maand_in_januari_is_december_van_vorig_jaar():
    result = parse_query("vorige maand", today=date(2027, 1, 5))
    assert (result.date_from, result.date_to) == (date(2026, 12, 1), date(2026, 12, 31))


def test_day_bounds_follow_dutch_time_also_in_summer():
    assert day_bounds(TODAY, TODAY) == (
        datetime(2026, 12, 22, 23, 0, tzinfo=UTC),
        datetime(2026, 12, 23, 23, 0, tzinfo=UTC),
    )
    summer = date(2026, 7, 1)
    assert day_bounds(summer, summer) == (
        datetime(2026, 6, 30, 22, 0, tzinfo=UTC),
        datetime(2026, 7, 1, 22, 0, tzinfo=UTC),
    )


def add_article(db, key, title, published_at, **extra):
    url = f"https://voorbeeld.nl/nieuws/{key}"
    db.add(
        ReadingArticle(
            user_id=OWNER,
            source_name=extra.pop("source_name", "NOS Nieuws"),
            url=url,
            url_hash=url,
            title=title,
            summary=extra.pop("summary", f"Korte intro bij {title}."),
            story_key=key,
            position=10,
            published_at=published_at,
            topics=[],
            also=[],
            version=1,
            **extra,
        )
    )


def search(client, query, view="latest"):
    response = client.get("/api/reading/articles", params={"view": view, "q": query})
    assert response.status_code == 200, response.text
    return {item["title"] for item in response.json()["items"]}


def test_search_api_uses_phrases_exclusions_and_dutch_days(client, login):
    login()
    local_today = parse_query("vandaag").date_from
    # Begin van vandaag in Nederlandse tijd, als UTC.
    start, _ = day_bounds(local_today, local_today)
    with SessionLocal() as db:
        add_article(db, "a", "Storm met code oranje in het noorden", start + timedelta(minutes=30))
        add_article(db, "b", "Oranje wint, code van de bond", start + timedelta(minutes=40))
        add_article(db, "c", "Storm raakt voetbalwedstrijd", start + timedelta(minutes=50))
        # Gisteren om 23:30 Nederlandse tijd: de daggrens is middernacht in Nederland, niet UTC.
        add_article(db, "d", "Storm van gisteren", start - timedelta(minutes=30))
        # Een rij zonder auteur (NULL) mag niet wegvallen bij een uitsluiting.
        add_article(db, "e", "Storm zonder auteur", start + timedelta(minutes=55), author=None)
        db.commit()

    assert search(client, '"code oranje"') == {"Storm met code oranje in het noorden"}
    assert search(client, "code oranje") == {
        "Storm met code oranje in het noorden",
        "Oranje wint, code van de bond",
    }
    assert search(client, "storm -voetbal") == {
        "Storm met code oranje in het noorden",
        "Storm van gisteren",
        "Storm zonder auteur",
    }
    assert search(client, "storm vandaag") == {
        "Storm met code oranje in het noorden",
        "Storm raakt voetbalwedstrijd",
        "Storm zonder auteur",
    }
    assert search(client, "storm gisteren") == {"Storm van gisteren"}
    # LIKE-tekens zijn gewone tekens.
    assert search(client, "100%") == set()
    assert search(client, "-storm -oranje") == set()


def test_search_note_names_ignored_terms():
    """R12: the ninth term is not silently dropped."""
    assert search_note("een twee drie vier vijf zes zeven acht") is None
    assert search_note("") is None and search_note("   ") is None
    assert search_note("een twee drie vier vijf zes zeven acht negen") == (
        "Alleen de eerste 8 woorden tellen mee; 1 zoekwoord genegeerd."
    )
    many = " ".join(f"woord{n}" for n in range(10)) + " " + " ".join(f"-weg{n}" for n in range(9))
    assert search_note(many) == "Alleen de eerste 8 woorden tellen mee; 3 zoekwoorden genegeerd."
    # Dates are not terms.
    assert search_note("een twee drie vier vijf zes zeven acht gisteren") is None


def test_list_answer_carries_the_search_note(client, login):
    login()
    plain = client.get("/api/reading/articles", params={"view": "latest", "q": "storm"}).json()
    assert plain["search_note"] is None
    long = client.get(
        "/api/reading/articles",
        params={"view": "latest", "q": "a1 b2 c3 d4 e5 f6 g7 h8 i9"},
    ).json()
    assert long["search_note"].startswith("Alleen de eerste 8 woorden")
