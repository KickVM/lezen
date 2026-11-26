"""Read-only IMAP client for fetching newspaper newsletters safely.

Every IMAP host is verified to resolve exclusively to public IP addresses (same SSRF
protection as feed downloads). Connections use EXAMINE (strictly read-only): messages are
never marked as read, moved or deleted.
"""

import imaplib
import ipaddress
import re
import ssl
from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from email.header import decode_header
from email.utils import parseaddr, parsedate_to_datetime

from app.reading import net

IMAP_TIMEOUT = 10
MAX_MESSAGE_BYTES = 3_000_000
HOST_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
IMAP_ERRORS = {
    "address": "Vul een geldige IMAP-server in, zoals imap.voorbeeld.nl.",
    "private": "Dit mailadres verwijst naar een intern of lokaal netwerk; dat gebruikt Lezen niet.",
    "credentials": (
        "Inloggen bij deze mailbox is mislukt. Controleer gebruikersnaam en app-wachtwoord."
    ),
    "permission": "De mailserver geeft geen toegang tot deze map.",
    "timeout": "De mailserver reageerde niet op tijd.",
    "unavailable": "De mailserver is tijdelijk niet bereikbaar.",
    "configuration": "De beveiligde opslag is nog niet ingesteld op de server.",
    "unreadable": (
        "Het opgeslagen mailwachtwoord kan niet worden ontsleuteld. Koppel de mailbox opnieuw."
    ),
    "missing": "De gekoppelde mailbox bestaat niet meer.",
}


class MailError(Exception):
    def __init__(self, code: str = "unavailable"):
        self.code = code
        super().__init__(code)


def explain(code: str | None) -> str | None:
    return IMAP_ERRORS.get(code, "Verbinden met de mailbox is mislukt.") if code else None


def check_imap_host(host: str, port: int = 993) -> str:
    cleaned = (host or "").strip().rstrip(".").lower()
    if not cleaned or len(cleaned) > 253:
        raise MailError("address")
    if port not in {143, 993}:
        raise MailError("address")
    try:
        ipaddress.ip_address(cleaned)
        literal = True
    except ValueError:
        literal = False
    if literal:
        if not net.public_ip(cleaned):
            raise MailError("private")
    else:
        if cleaned == "localhost" or cleaned.endswith(net.BLOCKED_SUFFIXES):
            raise MailError("private")
        if not HOST_RE.fullmatch(cleaned):
            raise MailError("address")
    try:
        addresses = net.resolve(cleaned, port)
    except net.FetchError as exc:
        raise MailError(exc.code) from None
    if not addresses or not all(net.public_ip(addr) for addr in addresses):
        raise MailError("private")
    return cleaned


def _connect(host: str, port: int, username: str, password: str, folder: str, use_ssl: bool):
    checked_host = check_imap_host(host, port)
    context = ssl.create_default_context()
    try:
        if use_ssl:
            conn = imaplib.IMAP4_SSL(
                checked_host, port, ssl_context=context, timeout=IMAP_TIMEOUT
            )
        else:
            conn = imaplib.IMAP4(checked_host, port, timeout=IMAP_TIMEOUT)
            conn.starttls(ssl_context=context)
    except TimeoutError:
        raise MailError("timeout") from None
    except OSError:
        raise MailError("unavailable") from None

    try:
        conn.login(username, password)
    except imaplib.IMAP4.error:
        _safe_logout(conn)
        raise MailError("credentials") from None
    except OSError:
        _safe_logout(conn)
        raise MailError("unavailable") from None

    # Always select with readonly=True (IMAP EXAMINE), never modifying flags or state.
    status, _ = conn.select(folder or "INBOX", readonly=True)
    if status != "OK":
        _safe_logout(conn)
        raise MailError("permission")
    return conn


def _safe_logout(conn) -> None:
    try:
        conn.logout()
    except Exception:
        pass


def test_connection(
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    folder: str = "INBOX",
    use_ssl: bool = True,
) -> None:
    conn = _connect(host, port, username, password, folder, use_ssl)
    _safe_logout(conn)


def _decode_header_value(raw: str | None) -> str:
    if not raw:
        return ""
    parts = []
    for chunk, encoding in decode_header(raw):
        if isinstance(chunk, bytes):
            try:
                parts.append(chunk.decode(encoding or "utf-8", errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts)


def _extract_html(raw_bytes: bytes) -> dict:
    msg = message_from_bytes(raw_bytes[:MAX_MESSAGE_BYTES])
    _, sender_email = parseaddr(_decode_header_value(msg.get("From")))
    received_at = None
    raw_date = msg.get("Date")
    if raw_date:
        try:
            parsed = parsedate_to_datetime(raw_date)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            received_at = parsed.astimezone(UTC).isoformat()
        except (TypeError, ValueError, OverflowError):
            received_at = None
    html_body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_maintype() == "multipart":
                continue
            if (part.get("Content-Disposition") or "").lower().startswith("attachment"):
                continue
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                try:
                    html_body = payload.decode(charset, errors="replace")
                except LookupError:
                    html_body = payload.decode("utf-8", errors="replace")
                break
    elif msg.get_content_type() == "text/html":
        payload = msg.get_payload(decode=True) or b""
        charset = msg.get_content_charset() or "utf-8"
        try:
            html_body = payload.decode(charset, errors="replace")
        except LookupError:
            html_body = payload.decode("utf-8", errors="replace")
    return {
        "sender": {"email": sender_email.strip().lower()},
        "received_at": received_at,
        "html_body": html_body,
    }


def fetch_messages(
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    folder: str,
    use_ssl: bool,
    sender: str,
    days: int = 3,
    limit: int = 8,
) -> list[dict]:
    """Read recent messages matching `sender` in read-only mode (EXAMINE + BODY.PEEK[])."""
    term = (sender[1:] if sender.startswith("@") else sender).replace('"', "")
    since = (datetime.now(UTC) - timedelta(days=days)).strftime("%d-%b-%Y")
    conn = _connect(host, port, username, password, folder, use_ssl)
    try:
        status, data = conn.uid("search", None, "SINCE", since, "FROM", f'"{term}"')
        if status != "OK" or not data or not data[0]:
            return []
        uids = data[0].split()[-limit:]
        messages = []
        for uid in reversed(uids):
            uid_str = uid.decode("ascii", errors="ignore")
            if not uid_str:
                continue
            f_status, fetched = conn.uid("fetch", uid, "(BODY.PEEK[])")
            if f_status != "OK" or not fetched:
                continue
            raw_bytes = None
            for part in fetched:
                if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], bytes):
                    raw_bytes = part[1]
                    break
            if not raw_bytes:
                continue
            parsed = _extract_html(raw_bytes)
            messages.append({"id": f"imap:{folder}:{uid_str}", **parsed})
        return messages
    except TimeoutError:
        raise MailError("timeout") from None
    except (imaplib.IMAP4.error, OSError):
        raise MailError("unavailable") from None
    finally:
        _safe_logout(conn)
