"""Full article text: fetch, judge (full or teaser), seal and store; newspaper logins.

Flow per article, like the feed job: claim a short lease (database), do the network work
without database locks, then save. A paid publisher uses the owner's sealed session cookies;
when the page says the session is no longer logged in, Lezen logs in once more with the
sealed login and saves the new cookies. A login that failed is not retried automatically
more than every few hours (no hammering of a newspaper's login), and captchas, two-step
verification and bot checks are never bypassed: the article keeps its intro and link.

Nothing here logs a password, cookie or article text; log lines carry only codes.
"""

import json
import logging
from datetime import UTC, timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit

from sqlalchemy import select

from app.core.database import SessionLocal, utcnow
from app.reading import extract, net, publishers, teletext
from app.reading.feeds import FeedError
from app.reading.models import ReadingArticle, ReadingLogin, ReadingSource
from app.reading.security import SealError, seal, unseal

logger = logging.getLogger("lezen")
LEASE = timedelta(minutes=3)
LOGIN_LEASE = timedelta(minutes=2)
RETRY_FAILED = timedelta(hours=6)
RETRY_LOGIN = timedelta(hours=6)
ALERT_AFTER = timedelta(hours=24)
TOP_N = 30
MAX_PER_RUN = 60
MAX_PER_SITE = 6
LONG_WORDS = 1200

LOGIN_ERRORS = {
    "credentials": "E-mailadres of wachtwoord klopt niet.",
    "challenge": "Inloggen vraagt om een extra controle; open de krant zelf.",
    "blocked": "De krant weigert inloggen buiten een gewone browser.",
    "subscription": "Ingelogd, maar dit account heeft geen abonnement met toegang.",
    "changed": "De inlogpagina van de krant is veranderd; Lezen herkent hem niet.",
    "unsupported": "Inloggen wordt voor deze krant niet ondersteund.",
    "configuration": "De beveiligde opslag voor Lezen is nog niet ingesteld op de server.",
    "unreadable": "De opgeslagen login kan niet worden ontsleuteld. Vul hem opnieuw in.",
    "timeout": "De krant reageerde niet op tijd.",
    "unavailable": "De krant is tijdelijk niet bereikbaar.",
    "limited": "De krant vraagt even te wachten.",
    "consent": "De privacymelding van de krant kon niet worden doorlopen.",
    "denied": "De krant stuurt door naar een onbekende inlogpagina.",
}


def aware(value):
    return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


def login_error(code):
    return LOGIN_ERRORS.get(code, "Inloggen is mislukt.") if code else None


def credentials_context(row):
    return f"login:{row.id}:credentials"


def session_context(row):
    return f"login:{row.id}:session"


def body_context(article_id):
    return f"article:{article_id}:body"


def login_for(db, user_id, key, lock=False):
    statement = select(ReadingLogin).where(
        ReadingLogin.user_id == user_id, ReadingLogin.publisher == key
    )
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return db.scalar(statement)


def failing_login_alerts(db, user_id, now=None):
    """Logins failing continuously for more than 24 hours."""
    now = aware(now or utcnow())
    rows = db.scalars(
        select(ReadingLogin)
        .where(
            ReadingLogin.user_id == user_id,
            ReadingLogin.status.in_(["failed", "challenge"]),
            ReadingLogin.failing_since.is_not(None),
        )
        .order_by(ReadingLogin.publisher)
    ).all()
    alerts = []
    for row in rows:
        if aware(row.failing_since) <= now - ALERT_AFTER:
            adapter = publishers.PUBLISHERS.get(row.publisher)
            if adapter is not None and adapter.browser_only:
                continue
            short = adapter.short if adapter else row.publisher
            alerts.append(
                {
                    "key": f"reading:login:{row.publisher}",
                    "publisher": row.publisher,
                    "title": f"Inloggen bij {short} lukt al een dag niet",
                    "url": "/instellingen",
                }
            )
    return alerts


def body_data(article):
    """The unsealed body payload of an article, or None (no text, or the key is missing)."""
    if not article.body_ciphertext:
        return None
    try:
        data = unseal(article.body_ciphertext, article.user_id, body_context(article.id))
    except SealError:
        return None
    return data if isinstance(data, dict) else None


def body_of(article):
    """The sealed blocks of an article, or None (no text, or the key is missing)."""
    data = body_data(article)
    blocks = data.get("blocks") if data else None
    return blocks if isinstance(blocks, list) else None


def body_saved_at(data):
    """When the stored text was last fetched successfully; None for texts saved before this
    was recorded. ``body_fetched_at`` is the last attempt, which may have failed."""
    value = data.get("at") if data else None
    return value if isinstance(value, str) else None


def reason(article, login, adapter):
    """Why there is no full text, in one short Dutch sentence (None when there is)."""
    status = article.body_status
    if status == "full":
        return None
    if adapter.browser_only and status in {None, "login", "teaser", "blocked", "challenge"}:
        return f"Opent in de app of browser van {adapter.short}"
    if status in {None, "login", "teaser"} and adapter.paid:
        if login is None:
            return f"Niet ingelogd bij {adapter.short}"
        if login.status == "challenge":
            return "Inloggen vraagt om een extra controle; open de krant zelf"
        if login.status == "failed":
            return f"Inloggen bij {adapter.short} is mislukt"
        if status == "teaser":
            return "Betaalmuur: dit account heeft geen toegang tot dit artikel"
        if status is not None:
            return f"Niet ingelogd bij {adapter.short}"
    if status is None:
        return None
    return {
        "teaser": "Betaalmuur: alleen het begin is openbaar",
        "challenge": "Inloggen vraagt om een extra controle; open de krant zelf",
        "blocked": "De site weigert automatisch ophalen; open het artikel op de site",
        "missing": "Het artikel bestaat niet meer op de site",
        "limited": "De site vraagt even te wachten; Lezen probeert het later opnieuw",
        "unsupported": "Voor deze bron is geen volledige tekst beschikbaar",
    }.get(status, "Ophalen van de volledige tekst is mislukt")


# ---------- Claim, network, save ----------


def eligible(article, login, now, force=False):
    if article.body_lease_until and aware(article.body_lease_until) > now:
        return False
    if force:
        return True
    status = article.body_status
    if status is None:
        return True
    if status in {"full", "unsupported", "missing"}:
        return False
    fetched = aware(article.body_fetched_at)
    if status in {"login", "teaser", "challenge", "blocked"} and login is not None:
        changed = max(
            (aware(v) for v in (login.updated_at, login.last_success_at) if v), default=None
        )
        if changed and (fetched is None or changed > fetched):
            return True
        return (status == "blocked" or login.status in {"failed", "challenge"}) and (
            fetched is None or fetched < now - RETRY_LOGIN
        )
    if status in {"login", "teaser", "challenge"} and login is None:
        return False
    return fetched is None or fetched < now - RETRY_FAILED


def claim(db, article_id, user_id, now, force=False):
    """Take the article's lease; returns what the network step needs, or None."""
    article = db.scalar(
        select(ReadingArticle)
        .where(ReadingArticle.id == article_id, ReadingArticle.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if article is None:
        db.rollback()
        return None
    adapter = publishers.for_url(article.url)
    login = login_for(db, user_id, adapter.key) if adapter.paid else None
    if not eligible(article, login, now, force):
        db.rollback()
        return None
    if not article.url.startswith(("http://", "https://")):
        article.body_status, article.body_fetched_at = "unsupported", now
        db.commit()
        return None
    article.body_lease_until = now + LEASE
    job = SimpleNamespace(
        article_id=article.id,
        user_id=user_id,
        url=article.url,
        title=article.title,
        lease_until=article.body_lease_until,
        adapter=adapter,
        login_id=login.id if login else None,
        login_version=login.version if login else None,
        login_lease=None,
        login_error=None,
        cookies=None,
        email=None,
        password=None,
        relogin=False,
    )
    # A browser-only newspaper opens in its own app: an older saved login and its cookies stay
    # unused (they can still be removed in Instellingen).
    if login is not None and not adapter.browser_only:
        try:
            secret = unseal(login.credentials_ciphertext, user_id, credentials_context(login))
            job.email, job.password = secret.get("email"), secret.get("password")
        except SealError as exc:
            job.login_error = exc.code
        if login.session_ciphertext:
            try:
                job.cookies = unseal(login.session_ciphertext, user_id, session_context(login))
            except SealError:
                pass
        recent_failure = (
            login.status in {"failed", "challenge"}
            and login.last_attempt_at
            and aware(login.last_attempt_at) > now - RETRY_LOGIN
        )
        # A browser-only newspaper blocks form logins: never try one automatically.
        job.relogin = bool(job.password) and not recent_failure and not adapter.browser_only
        if login.lease_until and aware(login.lease_until) > now:
            job.relogin = False
    db.commit()
    return job


def claim_login(db, job):
    if not job.relogin:
        return False
    now = utcnow()
    login = login_for(db, job.user_id, job.adapter.key, lock=True)
    if (
        login is None
        or login.id != job.login_id
        or login.version != job.login_version
        or (login.lease_until and aware(login.lease_until) > now)
        or (
            login.last_attempt_at
            and aware(login.last_attempt_at)
            > now
            - (RETRY_LOGIN if login.status in {"failed", "challenge"} else timedelta(seconds=30))
        )
    ):
        db.rollback()
        return False
    login.lease_until = job.login_lease = now + LOGIN_LEASE
    db.commit()
    return True


def gather(db, job, session_factory=None):
    """Fetch a page; reserve a login attempt only if the page needs authentication."""
    session_factory = session_factory or net.Session
    adapter = job.adapter
    result = SimpleNamespace(
        status="failed",
        error=None,
        blocks=None,
        words=None,
        authors=[],
        image=None,
        needs_login=False,
        login=None,  # None: not tried; "ok" or an error code
        cookies=None,
    )
    try:
        with session_factory(job.cookies) as session:
            number = teletext.article_number(job.url)
            if number:
                title, text = teletext.story(
                    teletext.page(number, lambda url, **_: teletext_response(session, url))[
                        "content"
                    ],
                    shorten=False,
                )
                if title[:500].casefold() != job.title.casefold() or not text:
                    result.status = "missing"
                else:
                    result.status = "full"
                    result.blocks = [{"type": "p", "text": text}]
                    result.words = len(text.split())
                return result
            page = adapter.open(session, job.url)
            destination = publishers.for_url(page.url)
            if destination.paid and destination.key != adapter.key:
                found = destination.read(page)
                if found.free is not True:
                    result.status = "teaser"
                    return result
            found = adapter.read(page)
            verdict = adapter.judge(page, found)
            if verdict in {"login", "teaser"} and job.login_error:
                result.error = job.login_error
            if verdict in {"login", "teaser"} and claim_login(db, job):
                try:
                    adapter.login(session, job.email, job.password)
                    result.login = "ok"
                except publishers.LoginError as exc:
                    result.login = exc.code
                except net.FetchError as exc:
                    result.login = exc.code
                except Exception as exc:
                    logger.warning(
                        json.dumps(
                            {
                                "event": "reading_login_failed",
                                "type": type(exc).__name__,
                            }
                        )
                    )
                    result.login = "changed"
                if result.login == "ok":
                    result.cookies = session.cookies()
                    page = adapter.open(session, job.url)
                    found = adapter.read(page)
                    verdict = adapter.judge(page, found)
            if result.login == "challenge":
                verdict = "challenge" if verdict != "full" else verdict
            if result.login == "ok":
                result.cookies = session.cookies()
    except (net.FetchError, FeedError) as exc:
        result.status, result.error = (
            ("limited", exc.code) if exc.code == "limited" else ("failed", exc.code)
        )
        return result
    except Exception as exc:  # one broken page must not stop the others
        logger.warning(json.dumps({"event": "reading_body_failed", "type": type(exc).__name__}))
        return result
    result.status = verdict
    result.authors, result.image = found.authors, found.image
    if verdict == "full":
        result.needs_login = adapter.paid and found.free is not True
        if result.needs_login and not (job.cookies or result.login == "ok"):
            result.status = "login"
            return result
        result.blocks, result.words = found.blocks, found.words
    return result


def teletext_response(session, url):
    response = session.get(url)
    if response.status != 200:
        raise net.FetchError("unavailable")
    return SimpleNamespace(body=response.text.encode())


def save(db, job, result, now):
    article = db.scalar(
        select(ReadingArticle)
        .where(ReadingArticle.id == job.article_id, ReadingArticle.user_id == job.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if article is None or aware(article.body_lease_until) != job.lease_until:
        db.rollback()
        return None
    login = None
    if job.login_lease or result.needs_login:
        login = login_for(db, job.user_id, job.adapter.key, lock=True)
        if login is not None and (login.id != job.login_id or login.version != job.login_version):
            login = None
    if result.needs_login and login is None:
        result.status, result.blocks = "login", None
    stored = False
    if result.status == "full" and result.blocks:
        try:
            article.body_ciphertext = seal(
                {"v": 1, "blocks": result.blocks, "at": now.isoformat()},
                job.user_id,
                body_context(article.id),
            )
            article.body_words = result.words
            stored = True
        except SealError:
            result.status, result.error = "failed", "configuration"
    if not stored and article.body_status != "full":
        article.body_ciphertext = None
    kept = not stored and article.body_status == "full"
    article.body_status = "full" if kept else result.status
    # An update of a stored text that failed keeps the old text but always records why, also
    # for an outcome without error code (a teaser now): the reader then shows its age.
    article.body_error = (result.error or result.status or "failed")[:24] if kept else result.error
    article.body_fetched_at = now
    article.body_lease_until = None
    if result.authors and not (article.author or "").strip():
        article.author = ", ".join(result.authors[:3])[:200]
    if result.image and (
        not article.image_url or not extract.image_url(article.image_url, article.url)
    ):
        article.image_url = result.image
    if job.login_lease and login is not None and aware(login.lease_until) == job.login_lease:
        if result.login:
            record_login(login, result.login, now)
        if result.cookies is not None and result.login == "ok":
            login.session_ciphertext = seal(result.cookies, job.user_id, session_context(login))
            login.session_saved_at = now
    db.commit()
    return article.body_status


def record_login(login, code, now):
    """Store the outcome of a login attempt (``ok`` or an error code)."""
    login.last_attempt_at = now
    login.lease_until = None
    if code == "ok":
        login.status, login.error_code = "ok", None
        login.last_success_at = now
        login.failing_since = None
    else:
        login.status = "challenge" if code == "challenge" else "failed"
        login.error_code = code[:24]
        login.failing_since = login.failing_since or now
        if code in {"credentials", "subscription", "challenge", "blocked"}:
            login.session_ciphertext = None
            login.session_saved_at = None
    login.updated_at = now


def fetch_now(db, user_id, article_id, force=True, session_factory=None):
    """'Volledige tekst ophalen' and opening an article: fetch this one article now."""
    now = utcnow()
    job = claim(db, article_id, user_id, now, force=force)
    if job is None:
        return None
    result = gather(db, job, session_factory)
    return save(db, job, result, utcnow())


def fetch_background(user_id, article_id):
    try:
        with SessionLocal() as db:
            fetch_now(db, user_id, article_id, force=False)
    except Exception as exc:
        logger.warning(json.dumps({"event": "reading_body_failed", "type": type(exc).__name__}))


# ---------- Testing a login ----------


def test_login(db, user_id, key, pause, session_factory=None):
    """'Inloggen testen': log in now and keep the session. Returns the outcome code."""
    session_factory = session_factory or net.Session
    adapter = publishers.PUBLISHERS[key]
    now = utcnow()
    login = login_for(db, user_id, key, lock=True)
    if login is None:
        db.rollback()
        return None
    if login.lease_until and aware(login.lease_until) > now:
        db.rollback()
        return "busy"
    if login.last_attempt_at and aware(login.last_attempt_at) > now - pause:
        db.rollback()
        return "pause"
    login.lease_until = lease_until = now + LOGIN_LEASE
    login_id = login.id
    version = login.version
    try:
        secret = unseal(login.credentials_ciphertext, user_id, credentials_context(login))
    except SealError as exc:
        record_login(login, exc.code, now)
        db.commit()
        return exc.code
    db.commit()
    code, cookies = "ok", None
    try:
        with session_factory(None) as session:
            adapter.login(session, secret.get("email") or "", secret.get("password") or "")
            cookies = session.cookies()
    except publishers.LoginError as exc:
        code = exc.code
    except net.FetchError as exc:
        code = exc.code
    except Exception as exc:  # noqa: BLE001
        logger.warning(json.dumps({"event": "reading_login_failed", "type": type(exc).__name__}))
        code = "changed"
    del secret
    login = db.scalar(
        select(ReadingLogin)
        .where(ReadingLogin.id == login_id, ReadingLogin.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if login is None or login.version != version or aware(login.lease_until) != lease_until:
        db.rollback()
        return "changed_during_test"
    record_login(login, code, utcnow())
    if code == "ok" and cookies is not None:
        login.session_ciphertext = seal(cookies, user_id, session_context(login))
        login.session_saved_at = utcnow()
    db.commit()
    return code


# ---------- Scheduled run ----------


def candidates(db, now, limit=MAX_PER_RUN):
    """Top of 'Voor jou' per owner plus saved articles that have no full text yet."""
    from app.reading.router import pick_lead, ranked

    if limit <= 0:
        return []

    owners = db.scalars(
        select(ReadingSource.user_id)
        .where(ReadingSource.enabled.is_(True))
        .union(select(ReadingArticle.user_id).where(ReadingArticle.saved_at.is_not(None)))
    )
    picked = []
    counts = {}
    for user_id in owners:
        logins = {
            row.publisher: row
            for row in db.scalars(select(ReadingLogin).where(ReadingLogin.user_id == user_id))
        }
        stories, subscribed = ranked(db, user_id, now)
        leads = [pick_lead(articles, subscribed) for articles, _ in stories[:TOP_N]]
        saved = db.scalars(
            select(ReadingArticle)
            .where(
                ReadingArticle.user_id == user_id,
                ReadingArticle.saved_at.is_not(None),
                ReadingArticle.body_ciphertext.is_(None),
            )
            .order_by(ReadingArticle.saved_at.desc())
            .limit(TOP_N)
        ).all()
        seen = set()
        for article in [*saved, *leads]:
            if article.id in seen:
                continue
            seen.add(article.id)
            adapter = publishers.for_url(article.url)
            if adapter.key == "ft":  # article pages sit behind a bot check: no useless requests
                continue
            if eligible(article, logins.get(adapter.key) if adapter.paid else None, now):
                site = net.site_of(urlsplit(article.url).hostname)
                if counts.get(site, 0) < MAX_PER_SITE:
                    counts[site] = counts.get(site, 0) + 1
                    picked.append((user_id, article.id, site))
                if len(picked) >= limit:
                    return picked
    return picked


def run(db, session_factory=None, limit=MAX_PER_RUN):
    """Fetch bounded batches for 'Voor jou' and 'Later lezen' without holding DB locks."""
    now = utcnow()
    picked = candidates(db, now, limit)
    db.rollback()
    summary = {"articles": 0, "full": 0, "failed": 0}
    for user_id, article_id, _ in picked:
        status = fetch_now(db, user_id, article_id, force=False, session_factory=session_factory)
        if status is None:
            continue
        summary["articles"] += 1
        if status == "full":
            summary["full"] += 1
        elif status not in {"login", "teaser"}:
            summary["failed"] += 1
    return summary
