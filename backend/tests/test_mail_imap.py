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
        def __init__(self, host, port, ssl_context=None, timeout=None):
            calls.append(("connect", host, port))

        def login(self, user, pw):
            calls.append(("login", user, pw == SECRET_MAIL_PW))
            return ("OK", [b"ok"])

        def select(self, folder, readonly=False):
            calls.append(("select", folder, readonly))
            return ("OK", [b"1"])

        def logout(self):
            calls.append(("logout",))
            return ("BYE", [b""])

    monkeypatch.setattr(imap.imaplib, "IMAP4_SSL", FakeIMAP)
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
        def __init__(self, host, port, ssl_context=None, timeout=None):
            pass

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

    monkeypatch.setattr(imap.imaplib, "IMAP4_SSL", FakeIMAP)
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
        c[0] == "uid" and c[1] == "fetch" and "(BODY.PEEK[])" in c[2] for c in recorded_calls
    )
