"""Article links from newspaper newsletters in a connected mailbox (read-only).

The owner marks a sender address or @domain as a newspaper source. BONK searches the
connected Gmail or Microsoft mailbox for recent mail from that sender (read-only scope,
nothing is marked or moved) and keeps links to articles on the newspaper's own site, with
the link text as title. Click-tracking links are only used when they carry the article
address as a parameter; BONK never follows them, so no click is registered.
"""

import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote, unquote, urlsplit

from app.mail import providers
from app.reading.feeds import parse_time
from app.reading.text import article_url, clean, url_key

LIMIT = 8
MAX_LINKS = 40
SENDER = re.compile(r"(?:[^@\s\"'()<>,;:\\]+)?@[a-z0-9.-]+\.[a-z]{2,}")
SKIP_PATH = re.compile(
    r"/(account|abonnement|abonneren|subscribe|unsubscribe|uitschrijven|afmelden|login|"
    r"inloggen|privacy|cookie|voorwaarden|terms|nieuwsbrief|nieuwsbrieven|newsletters?|"
    r"preferences|voorkeuren|colofon|contact|adverteren|app|apps|faq|help|service|"
    r"klantenservice|profiel|profile|puzzels?|shop|winkel|vacatures?)(/|$)",
    re.I,
)
SKIP_LABEL = re.compile(
    r"^(lees (meer|verder|het artikel|hier)|meer lezen|bekijk|klik hier|read (more|on)|"
    r"view (in|online)|online bekijken|afmelden|uitschrijven|unsubscribe|beheer|"
    r"open in browser|in je browser|webversie)",
    re.I,
)
SECOND_LEVEL = {"co.uk", "com.au", "co.nz", "org.uk", "ac.uk", "co.za"}


def normalize_sender(value):
    value = (value or "").strip().lower()
    if not SENDER.fullmatch(value):
        raise ValueError(value)
    return value


def default_domain(sender):
    """The site the newsletter links to: the sender's registrable domain (email.nrc.nl → nrc.nl)."""
    domain = sender.rsplit("@", 1)[-1]
    labels = domain.split(".")
    keep = 3 if ".".join(labels[-2:]) in SECOND_LEVEL else 2
    return ".".join(labels[-keep:])


def normalize_domain(value):
    value = (value or "").strip().lower().removeprefix("www.")
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", value) or len(value) > 253:
        raise ValueError(value)
    return value


def on_domain(url, domain):
    host = (urlsplit(url).hostname or "").lower()
    return host == domain or host.endswith("." + domain)


def sender_matches(address, sender):
    address = (address or "").strip().lower()
    if sender.startswith("@"):
        domain = sender[1:]
        host = address.rsplit("@", 1)[-1]
        return host == domain or host.endswith("." + domain)
    return address == sender


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.href = None
        self.label = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"style", "script", "head", "title"}:
            self.hidden += 1
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.label = []
        if tag == "img" and self.href is not None:
            alt = dict(attrs).get("alt")
            if alt:
                self.label.append(" " + alt + " ")

    def handle_endtag(self, tag):
        if tag in {"style", "script", "head", "title"} and self.hidden:
            self.hidden -= 1
        if tag == "a" and self.href is not None:
            self.links.append((self.href, "".join(self.label)))
            self.href = None

    def handle_data(self, data):
        if self.href is not None and not self.hidden:
            self.label.append(data)


def unwrap(href, domain):
    """The article address itself, or one carried in a tracking link's parameters."""
    if not href:
        return None
    if on_domain(href, domain):
        return href
    try:
        values = parse_qsl(urlsplit(href).query, True)
    except ValueError:
        return None
    for _, value in values:
        value = unquote(value)
        if value.startswith(("http://", "https://")) and on_domain(value, domain):
            return value
    return None


def links(html, domain, received_at=None):
    """Article items from a newsletter's HTML, in the order they appear."""
    parser = _Links()
    try:
        parser.feed(html or "")
    except Exception:  # noqa: BLE001  (odd markup: use what was found)
        pass
    items, seen = [], set()
    for href, label in parser.links:
        target = unwrap(href, domain)
        url = article_url(target, keep_query=False) if target else None
        if not url:
            continue
        path = urlsplit(url).path
        if len(path) < 12 or SKIP_PATH.search(path):
            continue
        title = clean(label, 300)
        if len(title) < 20 or SKIP_LABEL.match(title):
            continue
        key = url_key(url)
        if key in seen:
            continue
        seen.add(key)
        items.append(
            {
                "url": url,
                "title": title,
                "summary": "",
                "author": "",
                "categories": [],
                "published_at": received_at,
                "image_url": None,
                "position": len(items),
            }
        )
        if len(items) >= MAX_LINKS:
            break
    return items


def message_ids(provider, token, sender, days=3):
    term = sender[1:] if sender.startswith("@") else sender
    if provider == "gmail":
        data = providers.get_json(
            providers.GMAIL + "/messages",
            token,
            params={"q": f"from:{term} newer_than:{days}d", "maxResults": LIMIT},
        )
        values = data.get("messages") or []
        return [str(v["id"]) for v in values if isinstance(v, dict) and v.get("id")][:LIMIT]
    data = providers.get_json(
        providers.GRAPH + "/messages",
        token,
        params={"$search": f'"from:{term}"', "$top": LIMIT, "$select": "id,receivedDateTime"},
        headers={"Prefer": 'IdType="ImmutableId"'},
    )
    values = data.get("value") or []
    return [str(v["id"]) for v in values if isinstance(v, dict) and v.get("id")][:LIMIT]


def fetch(provider, token, sender, domain, cursor):
    """(items, new cursor) for new newsletters from this sender since the last run."""
    seen = list((cursor or {}).get("seen") or [])
    items = []
    for message_id in message_ids(provider, token, sender):
        key = url_key("mail:" + quote(message_id, safe=""))[:24]
        if key in seen:
            continue
        message = providers.message(provider, token, message_id)
        seen.append(key)
        if not sender_matches((message.get("sender") or {}).get("email"), sender):
            continue
        received = parse_time(message.get("received_at") or "")
        items.extend(links(message.get("html_body") or "", domain, received))
    return items, {"seen": seen[-200:]}
