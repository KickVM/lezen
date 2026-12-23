"""Article links from newspaper newsletters in a connected read-only IMAP mailbox.

The owner marks a sender address or @domain as a newspaper source. Lezen searches the
connected IMAP mailbox in read-only mode (EXAMINE, nothing is marked or moved) for recent
mail from that sender and keeps links to articles on the newspaper's own site, with the link
text as title. Click-tracking links are only used when they carry the article address as a
parameter; Lezen never follows them, so no click is registered.
"""

import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote, unquote, urlsplit

from app.mail import imap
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
# Subdomains that newsletter services use for click tracking (email.krant.nl/c/...): following
# such a link registers a personal click, so it never counts as an article address.
TRACKING_HOST = re.compile(
    r"(e|em|email|emails|mail|mailing|mailings|mailer|newsletter|newsletters|nieuwsbrief|"
    r"nieuwsbrieven|click|clicks|c|l|link|links|lnk|t|tr|track|tracking|trk|go|r|redirect|"
    r"url|u|mg|sg|ct|cl|o|open)\d*",
    re.I,
)
# Paths of redirect services, also on the newspaper's own host (krant.nl/r/...).
TRACKING_PATH = re.compile(
    r"^/(r|c|l|t|ct|ls|wf|e|click|clicks|track|tracking|redirect|redir|out|go|link|links)/",
    re.I,
)
# An article slug: words joined by hyphens (nieuwe-brug-over-het-ij-a12).
SLUG = re.compile(r"[a-z]+(-[a-z0-9]+){2,}", re.I)


def normalize_sender(value):
    value = (value or "").strip().lower()
    if not SENDER.fullmatch(value):
        raise ValueError(value)
    return value


def default_domain(sender):
    """The site the newsletter links to: the sender's registrable domain."""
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
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:  # a broken link in the newsletter: skip just this one
        return False
    return host == domain or host.endswith("." + domain)


def article_host(url, domain):
    """True for an address on the newspaper's site that is not a click-tracking link.

    The site itself (krant.nl, www.krant.nl) counts; another subdomain only when it is not a
    known tracking name and the path looks like an article slug.
    """
    if not on_domain(url, domain):
        return False
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if TRACKING_PATH.match(parts.path or "/"):
        return False
    if host in {domain, "www." + domain, "m." + domain}:
        return True
    label = host.split(".", 1)[0]
    if TRACKING_HOST.fullmatch(label):
        return False
    return any(SLUG.fullmatch(segment) for segment in parts.path.split("/"))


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
        return href if article_host(href, domain) else None
    try:
        values = parse_qsl(urlsplit(href).query, True)
    except ValueError:
        return None
    for _, value in values:
        # parse_qsl already decoded once; decode again only for a doubly encoded address.
        if not value.startswith(("http://", "https://")):
            value = unquote(value)
        if value.startswith(("http://", "https://")) and article_host(value, domain):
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
        try:
            target = unwrap(href, domain)
            url = article_url(target, keep_query=False) if target else None
        except ValueError:  # one broken link must not cost the other articles
            continue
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


def fetch(mailbox, sender, domain, cursor):
    """(items, new cursor) for new newsletters from this sender since the last run."""
    seen = list((cursor or {}).get("seen") or [])
    items = []
    messages = imap.fetch_messages(
        host=mailbox.imap_host,
        port=mailbox.imap_port,
        username=mailbox.username,
        password=mailbox.password,
        folder=mailbox.folder,
        use_ssl=mailbox.use_ssl,
        sender=sender,
        days=3,
        limit=LIMIT,
    )
    for message in messages:
        message_id = str(message.get("id") or "")
        if not message_id:
            continue
        key = url_key("mail:" + quote(message_id, safe=""))[:24]
        if key in seen:
            continue
        seen.append(key)
        if not sender_matches((message.get("sender") or {}).get("email"), sender):
            continue
        received = parse_time(message.get("received_at") or "")
        items.extend(links(message.get("html_body") or "", domain, received))
    return items, {"seen": seen[-200:]}
