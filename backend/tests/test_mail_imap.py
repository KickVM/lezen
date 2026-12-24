"""Read-only IMAP mailbox management, SSRF protection and newsletter extraction."""

import json
from email.message import EmailMessage

import pytest
from sqlalchemy import select

from app.core.database import SessionLocal
from app.mail import imap
from app.mail.models import MailAccount
from app.reading import net
from app.users.privacy import privacy_export

ORIGIN = {"Origin": "http://localhost:3000"}
OWNER = "test-owner"
SECRET_MAIL_PW = "app-wachtwoord-geheim-987"


@pytest.mark.parametrize(
    "host,port",
    [
        ("127.0.0.1", 993),
        ("localhost", 993),
        ("10.0.0.5", 993),
        ("192.168.1.10", 993),
        ("imap.local", 993),
        ("imap.voorbeeld.nl", 25),
    ],
)
def test_imap_rejects_private_hosts_and_invalid_ports(host, port):
    with pytest.raises(imap.MailError):
        imap.check_imap_host(host, port)


def test_mail_account_lifecycle_sealed_and_never_leaked(client, login, monkeypatch):
    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14"})
    login()

    private = client.post(
        "/api/mail/accounts",
        json={
            "name": "Intern",
            "email": "lezer@voorbeeld.nl",
            "imap_host": "127.0.0.1",
            "imap_port": 993,
            "username": "lezer@voorbeeld.nl",
            "password": SECRET_MAIL_PW,
        },
        headers=ORIGIN,
    )
    assert private.status_code == 422

    created = client.post(
        "/api/mail/accounts",
        json={
            "name": "Nieuwsbrieven",
            "email": "lezer@voorbeeld.nl",
            "imap_host": "imap.voorbeeld.nl",
            "imap_port": 993,
            "username": "lezer@voorbeeld.nl",
            "password": SECRET_MAIL_PW,
            "folder": "INBOX",
            "use_ssl": True,
        },
        headers=ORIGIN,
    )
    assert created.status_code == 201, created.text
    account = created.json()
    assert SECRET_MAIL_PW not in created.text
    assert "password_ciphertext" not in account

    listing = client.get("/api/mail/accounts")
    assert listing.status_code == 200
    assert len(listing.json()["accounts"]) == 1
    assert SECRET_MAIL_PW not in listing.text

    with SessionLocal() as db:
        row = db.scalar(select(MailAccount))
        assert row is not None and SECRET_MAIL_PW not in row.password_ciphertext
        export = privacy_export(db, OWNER)
        dumped = json.dumps(export)
        assert SECRET_MAIL_PW not in dumped and "password_ciphertext" not in dumped

    calls = []

    class FakeIMAP:
        def __init__(self, host, port, address, ssl_context=None, timeout=None):
            calls.append(("connect", host, port, address))

        def login(self, user, pw):
            calls.append(("login", user, pw == SECRET_MAIL_PW))
            return ("OK", [b"ok"])

        def select(self, folder, readonly=False):
            calls.append(("select", folder, readonly))
            return ("OK", [b"1"])

        def logout(self):
            calls.append(("logout",))
            return ("BYE", [b""])

    monkeypatch.setattr(imap, "PinnedIMAP4_SSL", FakeIMAP)
    tested = client.post(f"/api/mail/accounts/{account['id']}/test", headers=ORIGIN)
    assert tested.status_code == 200 and tested.json()["status"] == "ok"
    assert ("select", "INBOX", True) in calls

    deleted = client.delete(f"/api/mail/accounts/{account['id']}", headers=ORIGIN)
    assert deleted.status_code == 204
    assert client.get("/api/mail/accounts").json()["accounts"] == []


def test_imap_fetch_messages_uses_examine_and_peek(monkeypatch):
    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14"})
    msg = EmailMessage()
    msg["From"] = "Ochtendbrief <ochtend@krant.example.nl>"
    msg["Date"] = "Mon, 23 Nov 2026 06:00:00 +0000"
    msg["Subject"] = "Ochtendbrief"
    msg.set_content("Platte tekst")
    msg.add_alternative(
        '<html><body><a href="https://www.krant.example.nl/nieuws/2026/11/23/artikel-a1">'
        "Gemeente kiest voor nieuwe brug over het IJ</a></body></html>",
        subtype="html",
    )
    raw = msg.as_bytes()
    recorded_calls = []

    class FakeIMAP:
        def __init__(self, host, port, address, ssl_context=None, timeout=None):
            recorded_calls.append(("connect", host, address))

        def login(self, user, pw):
            return ("OK", [b"ok"])

        def select(self, folder, readonly=False):
            recorded_calls.append(("select", folder, readonly))
            return ("OK", [b"1"])

        def uid(self, command, *args):
            recorded_calls.append(("uid", command, args))
            if command == "search":
                return ("OK", [b"42"])
            if command == "fetch":
                return ("OK", [(b"42 (BODY[] {100})", raw)])
            return ("NO", [])

        def logout(self):
            return ("BYE", [b""])

    monkeypatch.setattr(imap, "PinnedIMAP4_SSL", FakeIMAP)
    messages = imap.fetch_messages(
        host="imap.voorbeeld.nl",
        port=993,
        username="lezer@voorbeeld.nl",
        password="geheim",
        folder="INBOX",
        use_ssl=True,
        sender="@krant.example.nl",
    )
    assert len(messages) == 1
    assert messages[0]["sender"]["email"] == "ochtend@krant.example.nl"
    assert "nieuwe brug over het IJ" in messages[0]["html_body"]
    assert ("select", "INBOX", True) in recorded_calls
    assert any(
        c[0] == "uid" and c[1] == "fetch" and "(BODY.PEEK[]<0.3000000>)" in c[2]
        for c in recorded_calls
    )
    assert ("connect", "imap.voorbeeld.nl", "93.184.215.14") in recorded_calls


class FakeSocket:
    def __init__(self, peer):
        self.peer = peer
        self.closed = False

    def getpeername(self):
        return (self.peer, 993)

    def close(self):
        self.closed = True


def test_imap_connects_to_the_checked_ip_not_a_new_dns_lookup(monkeypatch):
    """DNS rebinding: the host name may resolve elsewhere later; Lezen keeps the checked IP."""
    connected = []
    sock = FakeSocket("93.184.215.14")

    def create_connection(address, timeout=None):
        connected.append(address)
        return sock

    monkeypatch.setattr(imap.socket, "create_connection", create_connection)
    wrapped = []

    class Context:
        def wrap_socket(self, raw, server_hostname=None):
            wrapped.append((raw, server_hostname))
            return raw

    conn = object.__new__(imap.PinnedIMAP4_SSL)
    conn.host, conn.port, conn.lezen_address, conn.ssl_context = (
        "imap.voorbeeld.nl",
        993,
        "93.184.215.14",
        Context(),
    )
    assert conn._create_socket(5) is sock
    assert connected == [("93.184.215.14", 993)]
    # TLS (SNI and certificate) still uses the host name.
    assert wrapped == [(sock, "imap.voorbeeld.nl")]

    plain = object.__new__(imap.PinnedIMAP4)
    plain.port, plain.lezen_address = 143, "93.184.215.14"
    assert plain._create_socket(5) is sock
    assert connected[-1] == ("93.184.215.14", 143)


def test_imap_refuses_a_private_peer_after_connecting(monkeypatch):
    sock = FakeSocket("10.0.0.5")
    monkeypatch.setattr(imap.socket, "create_connection", lambda address, timeout=None: sock)
    with pytest.raises(imap.MailError) as caught:
        imap.pinned_socket("93.184.215.14", 993, 5)
    assert caught.value.code == "private" and sock.closed


def test_imap_resolve_returns_the_checked_address(monkeypatch):
    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14", "2606:2800:21f::1"})
    assert imap.resolve_imap_host(" IMAP.Voorbeeld.nl. ", 993) == (
        "imap.voorbeeld.nl",
        "93.184.215.14",
    )
    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14", "192.168.1.2"})
    with pytest.raises(imap.MailError) as caught:
        imap.resolve_imap_host("imap.voorbeeld.nl", 993)
    assert caught.value.code == "private"


def test_imap_without_starttls_never_falls_back_to_plain_text(monkeypatch):
    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14"})
    calls = []

    class FakePlain:
        def __init__(self, host, port, address, timeout=None):
            calls.append(("connect", host, port, address))

        def starttls(self, ssl_context=None):
            raise imap.imaplib.IMAP4.error("STARTTLS not supported")

        def login(self, user, pw):  # pragma: no cover - must never be reached
            calls.append(("login",))

        def logout(self):
            calls.append(("logout",))

    monkeypatch.setattr(imap, "PinnedIMAP4", FakePlain)
    with pytest.raises(imap.MailError) as caught:
        imap.test_connection(
            host="imap.voorbeeld.nl", port=143, username="lezer", password="x", use_ssl=False
        )
    assert caught.value.code == "unavailable"
    assert ("login",) not in calls and ("logout",) in calls


def test_imap_sender_with_accents_gives_a_clear_error(monkeypatch):
    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14"})

    class FakeIMAP:
        def __init__(self, host, port, address, ssl_context=None, timeout=None):
            pass

        def login(self, user, pw):
            return ("OK", [b"ok"])

        def select(self, folder, readonly=False):
            return ("OK", [b"1"])

        def uid(self, command, *args):
            # imaplib encodes command arguments as ASCII.
            " ".join(a for a in args if isinstance(a, str)).encode("ascii")
            return ("OK", [b""])

        def logout(self):
            return ("BYE", [b""])

    monkeypatch.setattr(imap, "PinnedIMAP4_SSL", FakeIMAP)
    with pytest.raises(imap.MailError) as caught:
        imap.fetch_messages(
            host="imap.voorbeeld.nl",
            port=993,
            username="lezer",
            password="x",
            folder="INBOX",
            use_ssl=True,
            sender="ochtend@café.example.nl",
        )
    assert caught.value.code == "sender"
    assert "accenten" in imap.explain("sender")


@pytest.mark.parametrize(
    ("search", "fetch", "expected"),
    [
        (("NO", [b"zoeken geweigerd"]), None, "search"),
        (("OK", [b""]), None, []),
        (("OK", [b"41 42"]), ("NO", []), "fetch"),
    ],
)
def test_imap_refused_search_or_fetch_is_an_error_not_an_empty_round(
    monkeypatch, search, fetch, expected
):
    """N05: a refused SEARCH or only failed FETCHes must not look like a quiet success."""
    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14"})

    class FakeIMAP:
        def __init__(self, *args, **kwargs):
            pass

        def login(self, user, pw):
            return ("OK", [b"ok"])

        def select(self, folder, readonly=False):
            return ("OK", [b"1"])

        def uid(self, command, *args):
            return search if command == "search" else fetch

        def logout(self):
            return ("BYE", [b""])

    monkeypatch.setattr(imap, "PinnedIMAP4_SSL", FakeIMAP)
    call = dict(
        host="imap.voorbeeld.nl", port=993, username="lezer@voorbeeld.nl", password="geheim",
        folder="INBOX", use_ssl=True, sender="@krant.example.nl",
    )
    if isinstance(expected, str):
        with pytest.raises(imap.MailError) as caught:
            imap.fetch_messages(**call)
        assert caught.value.code == expected
        assert imap.explain(expected).startswith("De mailserver")
        from app.reading.router import explain

        assert explain(expected).startswith("De mailserver")
    else:
        assert imap.fetch_messages(**call) == expected


def test_imap_folder_names_are_encoded_and_quoted():
    """N03: spaces, accents and '&' in a folder name (RFC 3501 examples for the encoding)."""
    assert imap._utf7("~peter/mail/台北/日本語") == (
        "~peter/mail/&U,BTFw-/&ZeVnLIqe-"
    )
    assert imap._utf7("Entwürfe") == "Entw&APw-rfe"
    assert imap._utf7("A&B") == "A&-B"
    assert imap.imap_folder("INBOX") == "INBOX" and imap.imap_folder("inbox") == "INBOX"
    assert imap.imap_folder("Nieuwsbrieven 2026") == '"Nieuwsbrieven 2026"'
    assert imap.imap_folder('Map "x"') == '"Map \\"x\\""'


def test_imap_select_error_is_a_clear_message_with_logout(monkeypatch):
    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14"})
    calls = []

    class FakeIMAP:
        def __init__(self, *args, **kwargs):
            pass

        def login(self, user, pw):
            return ("OK", [b"ok"])

        def select(self, folder, readonly=False):
            calls.append(folder)
            raise imap.imaplib.IMAP4.error("BAD mailbox")

        def logout(self):
            calls.append("logout")
            return ("BYE", [b""])

    monkeypatch.setattr(imap, "PinnedIMAP4_SSL", FakeIMAP)
    with pytest.raises(imap.MailError) as caught:
        imap.test_connection(host="imap.voorbeeld.nl", port=993, username="u", password="p",
                             folder="Kranten é")
    assert caught.value.code == "permission"
    assert calls == ['"Kranten &AOk-"', "logout"]
