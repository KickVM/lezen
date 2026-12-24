"""Fetch feeds and newsletters: every half hour via ``run-jobs`` and with "Nu verversen".

Per source a short lease keeps the scheduled job and the button from fetching at the same
time. Network requests run without a database lock (feeds in parallel); results are saved
afterwards, one source at a time. The lease end of a claim also identifies it: a round only
saves while the source still carries its own lease and is still switched on, so a round that
took longer than the lease can never overwrite the cursor, ETag or lease of a newer round.
"""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, timedelta
from types import SimpleNamespace

from sqlalchemy import or_, select

from app.core.database import utcnow
from app.mail.imap import MailError
from app.mail.models import MailAccount
from app.mail.router import unseal_password
from app.reading import feeds, net, newsletters, teletext
from app.reading.models import ReadingSource
from app.reading.store import Recent, cleanup, store_items

logger = logging.getLogger("lezen")
INTERVAL = timedelta(minutes=25)
LEASE = timedelta(minutes=5)
WORKERS = 6
FEED_ACCEPT = "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.5"


def aware(value):
    return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


def claim(db, source_id, now):
    """Take the lease and return what the network step needs (no ORM objects)."""
    row = db.scalar(select(ReadingSource).where(ReadingSource.id == source_id).with_for_update())
    if row is None or not row.enabled or (row.lease_until and aware(row.lease_until) > now):
        db.rollback()
        return None
    # Unique per round (microseconds): two claims of the same source never share a lease end.
    lease = utcnow() + LEASE
    row.lease_until = lease
    row.last_fetch_at = now
    job = SimpleNamespace(
        id=row.id,
        lease=lease,
        user_id=row.user_id,
        kind=row.kind,
        url=row.feed_url,
        etag=row.etag,
        modified=row.last_modified,
        account_id=row.mail_account_id,
        sender=row.sender,
        domain=row.link_domain,
        cursor=dict(row.cursor or {}),
        mailbox=None,
        error=None,
    )
    db.commit()
    if job.kind == "newsletter":
        account = db.scalar(
            select(MailAccount).where(
                MailAccount.id == job.account_id, MailAccount.user_id == job.user_id
            )
        )
        if account is None:
            job.error = "missing"
        else:
            try:
                password = unseal_password(account)
                job.mailbox = SimpleNamespace(
                    id=account.id,
                    imap_host=account.imap_host,
                    imap_port=account.imap_port,
                    username=account.username,
                    password=password,
                    folder=account.folder,
                    use_ssl=account.use_ssl,
                )
            except MailError as exc:
                db.rollback()
                job.error = exc.code
    return job


def gather(job, download):
    """Network only: (items, error, etag, modified, cursor)."""
    if job.error:
        return [], job.error, job.etag, job.modified, job.cursor
    try:
        if job.kind == "newsletter":
            items, cursor = newsletters.fetch(
                job.mailbox, job.sender, job.domain, job.cursor
            )
            return items, None, None, None, cursor
        if job.kind == "teletext":
            return teletext.fetch(download), None, None, None, job.cursor
        page = download(job.url, etag=job.etag, modified=job.modified, accept=FEED_ACCEPT)
        if page.body is None:
            return [], None, page.etag, page.last_modified, job.cursor
        feed = feeds.parse(page.body, page.url)
        return feed["items"], None, page.etag, page.last_modified, job.cursor
    except (net.FetchError, feeds.FeedError, MailError) as exc:
        return [], exc.code, job.etag, job.modified, job.cursor
    except Exception as exc:  # one broken source must not stop the others
        logger.warning(json.dumps({"event": "reading_fetch_failed", "type": type(exc).__name__}))
        return [], "invalid", job.etag, job.modified, job.cursor


def owns_lease(row, job) -> bool:
    return row.lease_until is not None and aware(row.lease_until) == aware(job.lease)


def save(db, job, result, now, recents):
    items, error, etag, modified, cursor = result
    row = db.scalar(select(ReadingSource).where(ReadingSource.id == job.id).with_for_update())
    if row is None or not owns_lease(row, job):
        # Deleted, or a newer round took over after our lease ran out: leave its state alone.
        db.rollback()
        return 0, None
    if not row.enabled:
        # Paused while fetching: keep nothing from this round, only release the lease.
        row.lease_until = None
        db.commit()
        return 0, None
    created = 0
    if not error:
        recent = recents.get(row.user_id) or Recent(db, row.user_id, now)
        recents[row.user_id] = recent
        created = store_items(db, row, items, now, recent)
        row.etag, row.last_modified = etag, modified
        row.cursor = cursor or {}
        row.last_success_at = now
        row.last_count = created
    row.last_error = error
    row.lease_until = None
    db.commit()
    return created, error


def refresh(db, source_ids, download=None, workers=WORKERS):
    """Fetch these sources now. Returns {"sources", "articles", "errors": [codes]}."""
    download = download or net.download
    now = utcnow()
    jobs = [job for source_id in source_ids if (job := claim(db, source_id, now))]
    db.rollback()
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(jobs) or 1))) as pool:
        results = list(pool.map(lambda job: gather(job, download), jobs))
    summary = {"sources": len(jobs), "articles": 0, "errors": []}
    recents = {}
    for job, result in zip(jobs, results, strict=True):
        try:
            created, error = save(db, job, result, now, recents)
        except Exception as exc:  # one source that cannot be saved must not stop the others
            db.rollback()
            # The recent titles may hold articles of the rolled-back batch: rebuild them.
            recents.pop(job.user_id, None)
            logger.warning(
                json.dumps({"event": "reading_save_failed", "type": type(exc).__name__})
            )
            created, error = 0, mark_failed(db, job)
        summary["articles"] += created
        if error:
            summary["errors"].append(error)
    return summary


def mark_failed(db, job):
    """After a failed save: record a safe error code and release our own lease (only ours)."""
    try:
        row = db.scalar(select(ReadingSource).where(ReadingSource.id == job.id).with_for_update())
        if row is not None and owns_lease(row, job):
            row.last_error = "store"
            row.lease_until = None
        db.commit()
    except Exception:  # noqa: BLE001  (the lease then simply runs out)
        db.rollback()
    return "store"


def due(db, now, user_id=None):
    statement = select(ReadingSource.id).where(
        ReadingSource.enabled.is_(True),
        or_(ReadingSource.last_fetch_at.is_(None), ReadingSource.last_fetch_at < now - INTERVAL),
    )
    if user_id:
        statement = statement.where(ReadingSource.user_id == user_id)
    return list(db.scalars(statement.order_by(ReadingSource.last_fetch_at.nulls_first())))


def run_all(db, download=None, bodies=True):
    """Scheduled run: every source that was not fetched in the last 25 minutes, cleanup, then
    the full text of the top of 'Voor jou' and of 'Later lezen' (when the key is set)."""
    from app.reading import fulltext
    from app.reading.security import configured

    now = utcnow()
    ids = due(db, now)
    db.rollback()
    summary = refresh(db, ids, download)
    summary["removed"] = cleanup(db, now)
    try:
        from app.auth.security import prune_sessions
        from app.core.jobs import prune_runs

        prune_sessions(db, now)
        prune_runs(db, now)
    except Exception as exc:  # housekeeping must not undo the feed results
        db.rollback()
        logger.warning(json.dumps({"event": "housekeeping_failed", "type": type(exc).__name__}))
    summary["full_text"] = 0
    if bodies and configured():
        try:
            summary["full_text"] = fulltext.run(db)["full"]
        except Exception as exc:  # full text must not undo the feed results
            db.rollback()
            logger.warning(
                json.dumps({"event": "reading_body_run_failed", "type": type(exc).__name__})
            )
    return summary
