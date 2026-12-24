"""Read RSS 2.0, RSS 1.0 (RDF) and Atom feeds, and find a site's feed via <link rel=alternate>.

XML is parsed with defusedxml (no DTDs or external entities). Only metadata is kept:
title, address, intro, author, section, categories, publication time and image address.
"""

import html.entities
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.reading import net, text

MAX_ITEMS = 120
FEED_TYPES = (
    "application/rss+xml",
    "application/atom+xml",
    "application/rdf+xml",
    "application/xml",
    "text/xml",
)
XML_NAMED = {"amp", "lt", "gt", "quot", "apos"}


class FeedError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def namespace(tag):
    return tag[1:].split("}", 1)[0] if isinstance(tag, str) and tag.startswith("{") else ""


def children(node, name):
    return [child for child in node if local(child.tag) == name]


def first_text(node, *names):
    for name in names:
        for child in children(node, name):
            value = "".join(child.itertext()).strip()
            if value:
                return value
    return ""


def parse_time(value):
    value = (value or "").strip()
    if not value:
        return None
    try:
        result = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=UTC)
    return result.astimezone(UTC)


def _numeric_entities(raw: str) -> str:
    """Feeds sometimes use HTML entities (&nbsp;) that XML does not know."""

    def replace(match):
        name = match[1]
        if name in XML_NAMED or name not in html.entities.name2codepoint:
            return match[0]
        return f"&#{html.entities.name2codepoint[name]};"

    raw = re.sub(r"&([A-Za-z][A-Za-z0-9]{1,31});", replace, raw)
    # A bare "&" (often in addresses) is not valid XML either.
    return re.sub(r"&(?!#\d{1,7};|#x[0-9A-Fa-f]{1,6};|[A-Za-z][A-Za-z0-9]{1,31};)", "&amp;", raw)


def root_of(data: bytes):
    try:
        return ElementTree.fromstring(data)
    except DefusedXmlException:
        raise FeedError("invalid") from None
    except (ElementTree.ParseError, LookupError, ValueError):
        pass  # also an unknown encoding in the XML declaration: retry as UTF-8 below
    try:
        decoded = data.decode("utf-8", errors="replace")
        decoded = re.sub(r"^\s*<\?xml[^>]*\?>", "", decoded)
        return ElementTree.fromstring(_numeric_entities(decoded).encode("utf-8"))
    except (DefusedXmlException, ElementTree.ParseError, LookupError, ValueError):
        raise FeedError("invalid") from None


def looks_like_feed(data: bytes) -> bool:
    head = data[:2000].lstrip().lower()
    return head.startswith(b"<?xml") or b"<rss" in head or b"<feed" in head or b"<rdf" in head


# Atom links that never point to the article page itself.
NOT_ARTICLE_RELS = {"self", "enclosure", "edit", "edit-media", "replies", "license", "hub"}


def _absolute(value, base_url):
    """A link made absolute against the feed address; "" when it is broken or not http(s)."""
    value = (value or "").strip()
    if not value:
        return ""
    try:
        joined = urljoin(base_url, value) if base_url else value
    except ValueError:
        return ""
    return joined if text.safe_link(joined) else ""


def item_link(node, atom, base_url=""):
    """The article address of a feed item: the RSS link (also a relative one), the HTML
    alternate of an Atom entry, another Atom link that is not self or an enclosure, or a
    permalink guid."""
    if not atom:
        found = _absolute(first_text(node, "link"), base_url)
        if found:
            return found
    links = [c for c in children(node, "link") if c.get("href")]
    for link in links:
        if link.get("rel", "alternate") == "alternate" and link.get("type", "text/html") in {
            "text/html",
            "",
        }:
            found = _absolute(link.get("href"), base_url)
            if found:
                return found
    for link in links:
        if link.get("rel", "alternate") not in NOT_ARTICLE_RELS:
            found = _absolute(link.get("href"), base_url)
            if found:
                return found
    for guid in children(node, "guid"):
        if guid.get("isPermaLink", "true").lower() != "false":
            found = _absolute("".join(guid.itertext()), base_url)
            if found:
                return found
    return ""


def item_image(node, description_images):
    candidates = []
    for child in node.iter():
        name = local(child.tag)
        kind = (child.get("type") or "").lower()
        if name == "enclosure" and kind.startswith("image/"):
            candidates.append(child.get("url"))
        elif name == "content" and namespace(child.tag).endswith("mrss/"):
            medium = child.get("medium")
            if medium == "image" or kind.startswith("image/") or (not medium and not kind):
                candidates.append(child.get("url"))
        elif name == "thumbnail" and namespace(child.tag).endswith("mrss/"):
            candidates.append(child.get("url"))
    candidates += description_images
    for value in candidates:
        link = text.image_link(value)
        if link:
            return link
    return None


def item_author(node):
    value = first_text(node, "creator")
    if not value:
        for author in children(node, "author"):
            value = first_text(author, "name") or "".join(author.itertext()).strip()
            if value:
                break
    match = re.fullmatch(r"\s*[^@\s]+@[^@\s]+\s*\((.+)\)\s*", value or "")
    if match:
        value = match[1]
    elif "@" in (value or ""):
        value = ""  # an e-mail address only: not shown
    return text.clean(value, 200)


def parse(data: bytes, base_url: str = "") -> dict:
    """{"title", "link", "items": [...]} for a feed, or FeedError("invalid")."""
    if not data or not looks_like_feed(data):
        raise FeedError("invalid")
    root = root_of(data)
    kind = local(root.tag).lower()
    if kind == "rss":
        channel = next(iter(children(root, "channel")), None)
        if channel is None:
            raise FeedError("invalid")
        nodes, atom, head = children(channel, "item"), False, channel
    elif kind == "rdf":
        head = next(iter(children(root, "channel")), root)
        nodes, atom = children(root, "item"), False
    elif kind == "feed":
        nodes, atom, head = children(root, "entry"), True, root
    else:
        raise FeedError("invalid")
    feed_title = text.clean(first_text(head, "title"), 120)
    feed_link = ""
    if atom:
        feed_link = item_link(head, True, base_url)
    else:
        feed_link = first_text(head, "link")
    items = []
    for position, node in enumerate(nodes[:MAX_ITEMS]):
        try:
            url = text.article_url(item_link(node, atom, base_url))
        except ValueError:  # one broken item must not cost the whole feed
            continue
        title = text.clean(first_text(node, "title"), 500)
        if not url or not title:
            continue
        raw_summary = first_text(node, "summary", "description", "encoded", "content")
        summary, images = text.plain(raw_summary, 600)
        if summary.lower() == title.lower():
            summary = ""
        categories = []
        for category in children(node, "category") + children(node, "subject"):
            value = category.get("term") or "".join(category.itertext())
            value = text.clean(value, 60)
            if value and value not in categories:
                categories.append(value)
        published = parse_time(
            first_text(node, "pubDate", "published", "date", "updated", "issued", "modified")
        )
        items.append(
            {
                "url": url,
                "title": title,
                "summary": summary,
                "author": item_author(node),
                "categories": categories[:12],
                "published_at": published,
                "image_url": item_image(node, images),
                "position": position,
            }
        )
    return {"title": feed_title, "link": text.safe_link(feed_link) or "", "items": items}


class _Alternates(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found = []
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        values = {k.lower(): (v or "") for k, v in attrs}
        if tag == "link":
            rel = values.get("rel", "").lower().split()
            kind = values.get("type", "").lower().split(";")[0].strip()
            if "alternate" in rel and kind in FEED_TYPES and values.get("href"):
                self.found.append((values["href"], text.clean(values.get("title", ""), 120)))
        elif tag == "title" and not self.title:
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def alternates(body: bytes, base_url: str):
    """Feed addresses announced by an HTML page, absolute and checked."""
    parser = _Alternates()
    try:
        parser.feed(body[:1_000_000].decode("utf-8", errors="replace"))
    except Exception:  # noqa: BLE001  (broken HTML: use what was found)
        pass
    result = []
    seen = set()
    for href, title in parser.found:
        try:
            url = net.check_url(urljoin(base_url, href))
        except (net.FetchError, ValueError):
            continue  # a broken or unsafe candidate: skip it, keep looking
        if url not in seen:
            seen.add(url)
            result.append({"url": url, "title": title or text.clean(parser.title, 120)})
            if len(result) == 8:
                break
    return result


def discover(url, download=None):
    """For a feed or web page address: [{"url", "title"}] of usable feeds (checked)."""
    download = download or net.download
    page = download(url, accept="application/rss+xml, application/atom+xml, text/html;q=0.8")
    if page.body and looks_like_feed(page.body):
        try:
            feed = parse(page.body, page.url)
            return [{"url": page.url, "title": feed["title"]}]
        except FeedError:
            pass
    found = alternates(page.body or b"", page.url)
    result = []
    for candidate in found[:4]:
        try:
            feed_page = download(candidate["url"], accept="application/rss+xml, */*")
            feed = parse(feed_page.body or b"", feed_page.url)
        except (net.FetchError, FeedError):
            continue
        result.append({"url": feed_page.url, "title": candidate["title"] or feed["title"]})
    if not result:
        raise FeedError("not_found")
    return result
