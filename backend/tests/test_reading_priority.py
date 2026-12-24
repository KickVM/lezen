"""'Altijd tonen in Voor jou': a source whose unread articles always come right after the lead.

Only made-up sources: "Voorbeeldbrief" is a rare newsletter-like source, "Dagblad ..." are
regular papers.
"""

from collections import Counter
from datetime import timedelta

from app.core.database import SessionLocal
from app.reading import router as reading_router
from app.reading.models import ReadingArticle, ReadingSource
from app.users.models import utcnow
from app.users.privacy import privacy_export

ORIGIN = {"Origin": "http://localhost:3000"}
OWNER = "test-owner"
RARE = "Voorbeeldbrief"


def source(db, name, **extra):
    row = ReadingSource(
        user_id=OWNER,
        kind="feed",
        name=name,
        feed_url=f"https://voorbeeld.nl/{name.lower().replace(' ', '-')}/rss",
        identity_hash=f"hash-{name}",
        **extra,
    )
    db.add(row)
    db.commit()
    return row.id


def story(db, source_id, name, key, title, *, hours, **extra):
    url = f"https://voorbeeld.nl/{name.lower().replace(' ', '-')}/{key}"
    row = ReadingArticle(**{
        "user_id": OWNER,
        "source_id": source_id,
        "source_name": name,
        "url": url,
        "url_hash": url,
        "title": title,
        "summary": f"Korte intro bij {title}.",
        "story_key": key,
        "position": 5,
        "published_at": utcnow() - timedelta(hours=hours),
        "topics": [],
        "also": [],
        "version": 1,
    } | extra)
    db.add(row)
    db.commit()
    return row.id


def foryou(client, query=""):
    response = client.get(f"/api/reading/articles?view=foryou{query}")
    assert response.status_code == 200, response.text
    return response.json()


def titles(page):
    return [item["title"] for item in page["items"]]


def test_always_show_is_a_source_setting_with_origin_check_and_export(client, login):
    login()
    with SessionLocal() as db:
        rare_id = source(db, RARE)
    listed = client.get("/api/reading/sources").json()["sources"][0]
    assert listed["always_show"] is False
    body = {"version": listed["version"], "always_show": True}
    assert client.patch(f"/api/reading/sources/{rare_id}", json=body).status_code == 403
    response = client.patch(f"/api/reading/sources/{rare_id}", json=body, headers=ORIGIN)
    assert response.status_code == 200, response.text
    assert response.json()["always_show"] is True
    assert client.get("/api/reading/sources").json()["sources"][0]["always_show"] is True
    with SessionLocal() as db:
        exported = privacy_export(db, OWNER)["reading_sources"]
        assert exported[0]["always_show"] is True
    undo = {"version": response.json()["version"], "always_show": False}
    response = client.patch(f"/api/reading/sources/{rare_id}", json=undo, headers=ORIGIN)
    assert response.json()["always_show"] is False


def test_always_shown_source_stays_seven_days_right_after_the_lead(client, login):
    login()
    with SessionLocal() as db:
        paper = source(db, "Dagblad Noord")
        rare = source(db, RARE, always_show=True)
        off = source(db, "Dagblad Uit", always_show=True, enabled=False)
        story(db, paper, "Dagblad Noord", "kabinet", "Kabinet valt over begroting", hours=1,
              position=0)
        story(db, paper, "Dagblad Noord", "haven", "Haven breidt uit", hours=3)
        story(db, rare, RARE, "r3", "Nieuwe modellen deze week", hours=72)
        story(db, rare, RARE, "r6", "Terugblik op de maand", hours=144)
        story(db, rare, RARE, "r8", "Oud overzicht", hours=192)
        story(db, off, "Dagblad Uit", "uit", "Bericht van een uitgezette bron", hours=72)
    page = foryou(client)
    assert titles(page) == [
        "Kabinet valt over begroting",
        "Nieuwe modellen deze week",
        "Terugblik op de maand",
        "Haven breidt uit",
    ]
    assert page["items"][1]["source_name"] == RARE
    # Teletekst keeps its own selection of the last day or two.
    teletext = client.get("/api/reading/articles?view=teletext").json()
    assert not {"Nieuwe modellen deze week", "Terugblik op de maand"} & set(titles(teletext))


def test_at_most_five_always_shown_stories_and_the_rest_ranks_as_usual(client, login):
    login()
    with SessionLocal() as db:
        paper = source(db, "Dagblad Noord")
        rare = source(db, RARE, always_show=True)
        story(db, paper, "Dagblad Noord", "lead", "Kabinet valt over begroting", hours=0.5,
              position=0)
        for hours in (1, 3, 5, 7, 9, 11, 130):
            story(db, rare, RARE, f"r{hours}", f"Brief van {hours} uur geleden", hours=hours)
    names = titles(foryou(client))
    assert names[:6] == [
        "Kabinet valt over begroting",
        *(f"Brief van {hours} uur geleden" for hours in (1, 3, 5, 7, 9)),
    ]
    # The sixth falls in the regular window and ranks as usual; the old one goes.
    assert names[6:] == ["Brief van 11 uur geleden"]


def test_always_shown_stories_do_not_count_for_the_limit_or_the_spread(client, login):
    login()
    papers = ("Dagblad Noord", "Dagblad Zuid", "Dagblad Oost", "Dagblad West")
    with SessionLocal() as db:
        for name in papers:
            paper = source(db, name)
            for number in range(15):
                story(db, paper, name, f"{name}-{number}", f"{name} bericht {number}", hours=2)
        rare = source(db, RARE, always_show=True)
        for hours in (1, 10, 20, 30, 40, 120, 140):
            story(db, rare, RARE, f"r{hours}", f"Brief van {hours} uur geleden", hours=hours)
    page = foryou(client)
    names = [item["source_name"] for item in page["items"]]
    limit = reading_router.FOR_YOU_LIMIT + reading_router.FOR_YOU_PRIORITY_LIMIT
    assert page["total"] == len(page["items"]) == limit
    assert names[1:6] == [RARE] * 5
    assert Counter(names) == {RARE: 5} | dict.fromkeys(papers, 10)
    assert titles(page)[1:6] == [f"Brief van {hours} uur geleden" for hours in (1, 10, 20, 30, 40)]


def test_read_less_and_sport_take_always_shown_stories_out(client, login):
    login()
    with SessionLocal() as db:
        paper = source(db, "Dagblad Noord")
        rare = source(db, RARE, always_show=True)
        story(db, paper, "Dagblad Noord", "lead", "Kabinet valt over begroting", hours=1,
              position=0)
        read_id = story(db, rare, RARE, "gelezen", "Al gelezen brief", hours=48)
        less_id = story(db, rare, RARE, "minder", "Brief over chips", hours=50)
        story(db, rare, RARE, "sport", "Clubnieuws van het weekend", hours=49, section="Sport")
        story(db, rare, RARE, "blijft", "Brief die blijft", hours=52)
    assert titles(foryou(client)) == [
        "Kabinet valt over begroting", "Al gelezen brief", "Brief over chips", "Brief die blijft",
    ]
    response = client.post(
        f"/api/reading/articles/{read_id}/state", json={"action": "read"}, headers=ORIGIN,
    )
    assert response.status_code == 200, response.text
    response = client.post(
        f"/api/reading/articles/{less_id}/less", json={"target": "story"}, headers=ORIGIN,
    )
    assert response.status_code == 200, response.text
    # Read: gone. "Minder van dit verhaal": no priority, it ranks as usual (rare source, so
    # still within the regular window of four days).
    assert titles(foryou(client)) == [
        "Kabinet valt over begroting", "Brief die blijft", "Brief over chips",
    ]
    sport = client.get("/api/reading/articles?view=sport").json()
    assert titles(sport) == ["Clubnieuws van het weekend"]


def test_always_shown_story_survives_many_newer_articles(client, login, monkeypatch):
    """R05: more recent articles than the row limit must not push out a valid priority story."""
    login()
    with SessionLocal() as db:
        paper = source(db, "Dagblad Druk")
        rare = source(db, RARE, always_show=True)
        for n in range(12):
            story(db, paper, "Dagblad Druk", f"druk{n}", f"Druk nieuws nummer {n} vandaag",
                  hours=1 + n / 10)
        story(db, rare, RARE, "oud-maar-geldig", "Overzicht van de week", hours=96)
    original = reading_router.ranked

    def small(db, user_id, now, query="", limit_rows=2500, **extra):
        return original(db, user_id, now, query, 10, **extra)

    monkeypatch.setattr(reading_router, "ranked", small)
    page = foryou(client)
    assert "Overzicht van de week" in titles(page)[:2]
