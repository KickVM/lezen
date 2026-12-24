"""Read-only IMAP client for fetching newspaper newsletters safely.

Every IMAP host is verified to resolve exclusively to public IP addresses (same SSRF
protection as feed downloads). The connection then goes to that checked IP address, never to
a fresh DNS lookup (no DNS rebinding), while TLS still verifies the certificate against the host
name. Connections use EXAMINE (strictly read-only): messages are never marked as read, moved
or deleted, and each message is fetched only up to MAX_MESSAGE_BYTES (BODY.PEEK[]<0.n>).
"""

import base64
import imaplib
import ipaddress
import re
import socket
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
    "sender": "De mailserver kan niet zoeken op een afzender met letters met accenten.",
    "search": "De mailserver weigerde de zoekopdracht. Lezen probeert het later opnieuw.",
    "fetch": "De mailserver gaf de nieuwsbrieven niet vrij. Lezen probeert het later opnieuw.",
}


class MailError(Exception):
    def __init__(self, code: str = "unavailable"):
        self.code = code
        super().__init__(code)


def explain(code: str | None) -> str | None:
    return IMAP_ERRORS.get(code, "Verbinden met de mailbox is mislukt.") if code else None


def resolve_imap_host(host: str, port: int = 993) -> tuple[str, str]:
    """The cleaned host name and one checked public IP address to connect to."""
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
    address = min(addresses, key=lambda value: (ipaddress.ip_address(value).version, value))
    return cleaned, address


def check_imap_host(host: str, port: int = 993) -> str:
    return resolve_imap_host(host, port)[0]


def pinned_socket(address: str, port: int, timeout) -> socket.socket:
    """A TCP connection to an already checked IP; the peer is checked again after connecting."""
    sock = socket.create_connection((address, port), timeout)
    try:
        peer = sock.getpeername()[0]
    except OSError:
        peer = None
    if not peer or not net.public_ip(peer):
        sock.close()
        raise MailError("private")
    return sock


class PinnedIMAP4(imaplib.IMAP4):
    """IMAP (STARTTLS) to a checked IP; ``host`` stays the name for TLS verification."""

    def __init__(self, host: str, port: int, address: str, timeout=None):
        self.lezen_address = address
        super().__init__(host, port, timeout=timeout)

    def _create_socket(self, timeout):
        return pinned_socket(self.lezen_address, self.port, timeout)


class PinnedIMAP4_SSL(imaplib.IMAP4_SSL):  # noqa: N801  (mirrors imaplib.IMAP4_SSL)
    """IMAP over TLS to a checked IP, with SNI and certificate check on the host name."""

    def __init__(self, host: str, port: int, address: str, ssl_context=None, timeout=None):
        self.lezen_address = address
        super().__init__(host, port, ssl_context=ssl_context, timeout=timeout)

    def _create_socket(self, timeout):
        sock = pinned_socket(self.lezen_address, self.port, timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)


def _connect(host: str, port: int, username: str, password: str, folder: str, use_ssl: bool):
    checked_host, address = resolve_imap_host(host, port)
    context = ssl.create_default_context()
    conn = None
    try:
        if use_ssl:
            conn = PinnedIMAP4_SSL(
                checked_host, port, address, ssl_context=context, timeout=IMAP_TIMEOUT
            )
        else:
            conn = PinnedIMAP4(checked_host, port, address, timeout=IMAP_TIMEOUT)
            conn.starttls(ssl_context=context)
    except TimeoutError:
        if conn is not None:
            _safe_logout(conn)
        raise MailError("timeout") from None
    except (OSError, imaplib.IMAP4.error):
        # Includes TLS errors and a server without STARTTLS: never fall back to plain text.
        if conn is not None:
            _safe_logout(conn)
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
    try:
        status, _ = conn.select(imap_folder(folder or "INBOX"), readonly=True)
    except (imaplib.IMAP4.error, OSError, UnicodeError):
        status = "NO"
    if status != "OK":
        _safe_logout(conn)
        raise MailError("permission")
    return conn


def _utf7(text: str) -> str:
    """Modified UTF-7 for IMAP mailbox names (RFC 3501, 5.1.3)."""
    out, pending = [], []

    def flush():
        if pending:
            raw = "".join(pending).encode("utf-16-be")
            out.append("&" + base64.b64encode(raw).decode().rstrip("=").replace("/", ",") + "-")
            pending.clear()

    for char in text:
        if 0x20 <= ord(char) <= 0x7E:
            flush()
            out.append("&-" if char == "&" else char)
        else:
            pending.append(char)
    flush()
    return "".join(out)


def imap_folder(name: str) -> str:
    """A folder name as IMAP wants it: modified UTF-7 and quoted, so "Nieuwsbrieven 2026" or
    "Archief/Kranten é" work. INBOX stays as it is."""
    if name.upper() == "INBOX":
        return "INBOX"
    encoded = _utf7(name).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{encoded}"'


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
        # A refused search is an error, not "no newsletters": otherwise the source would show a
        # fresh success while nothing could be read.
        if status != "OK":
            raise MailError("search")
        if not data or not data[0]:
            return []
        uids = data[0].split()[-limit:]
        messages = []
        failed = 0
        for uid in reversed(uids):
            uid_str = uid.decode("ascii", errors="ignore")
            if not uid_str:
                continue
            # Partial fetch: a newsletter with large attachments never exceeds the limit.
            f_status, fetched = conn.uid("fetch", uid, f"(BODY.PEEK[]<0.{MAX_MESSAGE_BYTES}>)")
            if f_status != "OK" or not fetched:
                failed += 1  # not returned, so not marked as seen: the next round tries again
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
        if failed and not messages:
            raise MailError("fetch")
        return messages
    except TimeoutError:
        raise MailError("timeout") from None
    except (imaplib.IMAP4.error, OSError):
        raise MailError("unavailable") from None
    except UnicodeError:
        # IMAP search terms are ASCII; a sender with other characters cannot be searched.
        raise MailError("sender") from None
    finally:
        _safe_logout(conn)
