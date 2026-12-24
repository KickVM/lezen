"""Article text from a news page, as safe structured blocks (never HTML).

The result is a list of blocks with plain text only::

    {"type": "p", "text": "..."}            paragraph
    {"type": "h", "text": "..."}            intermediate heading
    {"type": "quote", "text": "..."}        quote
    {"type": "list", "ordered": False, "items": ["...", "..."]}
    {"type": "img", "src": "https://...", "caption": "..."}
    {"type": "time", "text": "14:32", "at": "2026-12-06T13:32:00+00:00"}   liveblog update

Time blocks only appear for a liveblog: from JSON-LD ``liveBlogUpdate`` or when the page
carries at least ``LIVE_MIN_UPDATES`` time stamps (``<time>`` or a lone "14:32"). Every time
block starts an update; the reader groups the blocks that follow it.

Scripts, styles, forms, embeds, trackers and attributes never get through: only text and
an https image address are kept, and the page renders these as text nodes. The article
container comes from the publisher adapter (CSS selectors) or, failing that, from a small
readability-style score (where do the long paragraphs sit?). When the page carries
structured data (JSON-LD ``articleBody``) with clearly more text, that wins.
"""

import html as entities
import json
import re
from base64 import b64decode
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, NavigableString, Tag

from app.reading import net
from app.reading import text as reading_text

MAX_HTML = 3_000_000
MAX_BLOCKS = 400
MAX_WORDS = 30_000
MAX_IMAGES = 12
LIVE_MIN_UPDATES = 3  # time stamps in a page before Lezen treats them as liveblog updates
MAX_LIVE_UPDATES = 150
MAX_LIVE_SCAN = 2000  # updates looked at before choosing the newest MAX_LIVE_UPDATES
# A lone time stamp: "14:32", "14.32 uur", "vandaag 09:05", "6 dec 14:32", "za 21:10".
TIME_ONLY = re.compile(
    r"^(?:(?:vandaag|gisteren|maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag|"
    r"ma|di|wo|do|vr|za|zo)\.?,?\s+|\d{1,2}\s+[a-z]{3,9}\.?\s+(?:\d{4},?\s+)?)?"
    r"(?:om\s+)?(?:[01]?\d|2[0-3])[:.][0-5]\d(?:\s*uur)?$",
    re.I,
)
IMAGE_TRACKING_PARAM = re.compile(r"^(tracker|tracking|cb|cachebust|rand|_)$", re.I)
IMAGE_SIZE = re.compile(r"[0-9]{1,6}")
IMAGE_SIZE_PATH = re.compile(r"(?:/(?:w|h)/[0-9]{1,6})+(?=/|$)")
IMAGE_TRANSFORMS = {"w", "width", "h", "height", "dpr", "q", "quality", "fm", "format", "fit"}
DPG_IMAGE = re.compile(
    r"(?:[a-f0-9]+/)?dio/([0-9]+)/(?:fit-width/([0-9]{1,6})"
    r"|focus-and-fill/[0-9.]+/[0-9.]+/([0-9]{1,6})/[0-9]{1,6})"
)
IMAGE_CDN_PATHS = {
    "image.volkskrant.nl": re.compile(r"(/\d+)/(?:width|feature-crop)/([0-9]{1,6})/.*"),
    "images.cdn.nos.nl": re.compile(
        r"(/.+)/[0-9]+x[0-9]+x[0-9]+x[0-9]+-([0-9]{1,6})x[0-9]+\.(?:webp|jpe?g|png)"
    ),
    "images.nu.nl": re.compile(r"(/m/[a-z0-9]+)_(?:sqr|std|wd)([0-9]{1,6})/.*"),
}
TRACKER_HOSTS = (
    "doubleclick.net",
    "googlesyndication.com",
    "google-analytics.com",
    "googletagmanager.com",
    "scorecardresearch.com",
    "facebook.com",
    "connect.facebook.net",
    "adnxs.com",
    "outbrain.com",
    "taboola.com",
    "quantserve.com",
    "criteo.com",
    "rubiconproject.com",
)
TRACKER_SUBDOMAIN = re.compile(
    r"(^|\.)(tracker|pixel|pixels|beacon|telemetry|analytics|metrics)\.", re.I
)
SKIP_IMAGE_PATH = re.compile(r"\.(?:svg|ico)$|/(?:pixel|beacon|spacer|1x1)(?:\.[a-z]+)?$", re.I)
NON_PHOTO_CLASS = re.compile(
    r"\b(icon|avatar|logo|badge|emoji|author-?image|author-?photo|profile-?pic|share|social)\b",
    re.I,
)
DROP = {
    "script",
    "style",
    "noscript",
    "iframe",
    "form",
    "nav",
    "footer",
    "aside",
    "svg",
    "button",
    "input",
    "select",
    "textarea",
    "template",
    "object",
    "embed",
    "video",
    "audio",
    "canvas",
    "dialog",
    "link",
    "meta",
    "h1",
}
HEADINGS = {"h2", "h3", "h4", "h5", "h6"}
BLOCK_TAGS = [
    "p",
    "div",
    "section",
    "article",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "ul",
    "ol",
    "blockquote",
    "figure",
    "table",
    "img",
    "picture",
]
NEGATIVE = re.compile(
    r"comment|share|social|related|recommend|newsletter|promo|advert|adslot|banner|sponsor|"
    r"cookie|subscribe|abonneer|upsell|footer|breadcrumb|byline|toolbar|popup|modal|"
    r"read-?more|lees-?ook|lees-?meer|outbrain|taboola|widget|sidebar|navigation|menu|"
    r"skip-?link|sr-only|visually-?hidden|author-?bio|tags?-?list|teaser-?list|interessant",
    re.I,
)
POSITIVE = re.compile(r"article|content|body|story|text|post|entry|paragraph|paywall", re.I)
# A heading like this ends the article: what follows is related material.
STOP = re.compile(
    r"^(lees ook|lees meer|meer over|bekijk ook|interessant voor jou|gerelateerd|related|"
    r"meer nieuws|ook interessant|meest gelezen|populair|net binnen|aanbevolen|"
    r"read more|more on this)\b",
    re.I,
)
BOILERPLATE = re.compile(
    r"^(lees ook|lees meer|lees verder|bekijk ook|volg ons|word abonnee|meld je aan|"
    r"abonneer|deel dit|delen:|luister ook|kijk ook|advertentie|read more|sign up)\b",
    re.I,
)
ARTICLE_TYPES = {
    "article",
    "newsarticle",
    "reportagenewsarticle",
    "analysisnewsarticle",
    "opinionnewsarticle",
    "backgroundnewsarticle",
    "reviewnewsarticle",
    "blogposting",
    "liveblogposting",
}


@dataclass
class Extracted:
    blocks: list = field(default_factory=list)
    words: int = 0
    free: bool | None = None  # JSON-LD isAccessibleForFree, when the page states it
    paywall_selectors: list = field(default_factory=list)
    authors: list = field(default_factory=list)
    image: str | None = None


def has_live_updates(blocks):
    """Whether stored blocks carry liveblog updates (time blocks)."""
    return sum(1 for b in blocks or [] if isinstance(b, dict) and b.get("type") == "time") >= 2


def iso_time(value):
    """An ISO time stamp with a time zone, or None (naive or unreadable values are dropped)."""
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        found = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return found.isoformat() if found.tzinfo else None


def clean(text):
    return " ".join((text or "").split())


def text_of(node):
    """Plain text of an element; <br> becomes a space, inline tags do not add spaces."""
    parts = []
    for item in node.descendants:
        if isinstance(item, NavigableString):
            if type(item) is NavigableString or item.__class__.__name__ == "CData":
                parts.append(str(item))
        elif isinstance(item, Tag) and item.name == "br":
            parts.append(" ")
    return clean("".join(parts))


def words_in(text):
    return len(text.split())


def image_url(value, base):
    if not value:
        return None
    value = value.strip()
    if value.startswith("//"):
        value = "https:" + value
    try:
        value = urljoin(base, value) if base else value
        url = net.check_url(value)
    except (ValueError, net.FetchError):
        return None
    parts = urlsplit(url)
    hostname = (parts.hostname or "").lower()
    if parts.scheme != "https" or not hostname:
        return None
    if any(hostname == host or hostname.endswith("." + host) for host in TRACKER_HOSTS):
        return None
    if TRACKER_SUBDOMAIN.search(hostname) or SKIP_IMAGE_PATH.search(parts.path or ""):
        return None
    # Keep functional image-CDN query parameters (e.g. w, fm, q, sig), strip tracking ones.
    params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if not reading_text.TRACKING.match(k) and not IMAGE_TRACKING_PARAM.match(k)
    ]
    cleaned_query = urlencode(params, doseq=True)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, cleaned_query, ""))


def image_variant(url):
    """Return a comparison key and requested width. Keep the download URL intact."""
    parts = urlsplit(url)
    pattern = IMAGE_CDN_PATHS.get(parts.hostname)
    if pattern and (match := pattern.fullmatch(parts.path)):
        asset, width = match.groups()
        return (parts.netloc, asset, ()), int(width)
    if parts.hostname in {"images.ad.nl", "images.volkskrant.nl"}:
        # DPG embeds the asset ID, resize or crop and optional signature in a base64 token.
        token = parts.path.lstrip("/").partition("/")[0]
        try:
            decoded = b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            match = DPG_IMAGE.fullmatch(decoded.decode("ascii"))
        except ValueError:
            match = None
        if match:
            asset, fit_width, crop_width = match.groups()
            return (parts.netloc, f"/dio/{asset}", ()), int(fit_width or crop_width)

    params = parse_qsl(parts.query, keep_blank_values=True)
    path_width = re.search(r"/w/([0-9]{1,6})(?=/|$)", parts.path)
    query_widths = [
        int(value) for key, value in params if key in {"w", "width"} and IMAGE_SIZE.fullmatch(value)
    ]
    width = max(query_widths, default=int(path_width[1]) if path_width else 0)
    identity_params = tuple(sorted(
        (key, value) for key, value in params if key not in IMAGE_TRANSFORMS
    ))
    return (parts.netloc, IMAGE_SIZE_PATH.sub("", parts.path), identity_params), width


def merge_image_variants(first, second):
    """Combine two adjacent versions of an image, keeping its caption and sharper URL."""
    first_key, first_width = image_variant(first["src"])
    second_key, second_width = image_variant(second["src"])
    if first_key != second_key:
        return None
    preferred = second if second_width > first_width else first
    return {**preferred, "caption": first.get("caption") or second.get("caption", "")}


def _srcset_candidates(raw):
    candidates = []
    # A comma is part of some CDN URL paths. Treat it as a separator only when
    # followed by whitespace and a URL start, or after a srcset descriptor.
    parts = re.split(r",(?=\s+(?:https?://|//|/))|(?<=\d[wWxX]),\s*", raw or "")
    for part in parts:
        bits = part.strip().split()
        if not bits:
            continue
        size = 0
        if len(bits) > 1:
            descriptor = bits[1].lower()
            if descriptor.endswith("w") and descriptor[:-1].isdigit():
                size = int(descriptor[:-1])
            elif descriptor.endswith("x"):
                try:
                    size = int(float(descriptor[:-1]) * 1000)
                except ValueError:
                    size = 0
        candidates.append((size, bits[0]))
    return candidates


def best_src(img, base, picture=None):
    candidates = []
    if picture is not None:
        for source in picture.find_all("source"):
            mime = (source.get("type") or "").lower()
            allowed_mimes = {"image/jpeg", "image/jpg", "image/png", "image/webp", "image/avif"}
            if mime and mime not in allowed_mimes:
                continue
            for attr in ("srcset", "data-srcset"):
                candidates.extend(_srcset_candidates(source.get(attr)))
    if img is not None:
        for attr in ("srcset", "data-srcset"):
            candidates.extend(_srcset_candidates(img.get(attr)))
    if candidates:
        candidates.sort(key=lambda c: c[0])
        for _, raw_url in reversed(candidates):
            found = image_url(raw_url, base)
            if found:
                return found
    if img is not None:
        for attr in ("src", "data-src", "data-lazy-src", "data-original", "data-url"):
            value = img.get(attr) or ""
            if value and not value.startswith("data:"):
                found = image_url(value, base)
                if found:
                    return found
    return None


def tiny(img, *, has_caption=False):
    if img is None:
        return False
    for attr in ("width", "height"):
        value = str(img.get(attr) or "").strip().removesuffix("px")
        if value.isdigit() and int(value) <= 24:
            return True
    if not has_caption:
        label = " ".join([*(img.get("class") or []), img.get("id") or ""])
        if label and NON_PHOTO_CLASS.search(label):
            return True
    return False


def ld_items(soup):
    """Article objects from JSON-LD (also inside @graph and lists)."""
    found = []

    def visit(value, depth=0):
        if depth > 4:
            return
        if isinstance(value, list):
            for item in value[:50]:
                visit(item, depth + 1)
        elif isinstance(value, dict):
            kinds = value.get("@type")
            kinds = kinds if isinstance(kinds, list) else [kinds]
            if any(str(k).lower() in ARTICLE_TYPES for k in kinds if k):
                found.append(value)
            if "@graph" in value:
                visit(value["@graph"], depth + 1)

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text() or ""
        if len(raw) > 2_000_000:
            continue
        try:
            visit(json.loads(raw))
        except (ValueError, RecursionError):
            continue
    return found


def _page_key(value, base):
    """An address reduced to host and path, to compare canonical and JSON-LD addresses."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parts = urlsplit(urljoin(base, value.strip()))
    except ValueError:
        return None
    host = (parts.hostname or "").lower().removeprefix("www.")
    return f"{host}{parts.path.rstrip('/')}" if host else None


def _item_keys(item, base):
    values = [item.get("url"), item.get("@id")]
    page = item.get("mainEntityOfPage")
    values += [page.get("@id"), page.get("url")] if isinstance(page, dict) else [page]
    return {key for value in values if (key := _page_key(value, base))}


def main_items(items, soup, base):
    """The JSON-LD article(s) about this page, not related articles listed on it.

    First by address (canonical link, og:url or the page itself against url, @id or
    mainEntityOfPage), then by headline against og:title or the title. When nothing points to
    one item, all items count, as before.
    """
    if len(items) <= 1:
        return items
    pages = set()
    canonical = soup.find("link", rel="canonical")
    og_url = soup.find("meta", attrs={"property": "og:url"})
    for value in (canonical.get("href") if canonical else None,
                  og_url.get("content") if og_url else None, base):
        if key := _page_key(value, base):
            pages.add(key)
    by_address = [item for item in items if _item_keys(item, base) & pages]
    if by_address:
        return by_address
    og_title = soup.find("meta", attrs={"property": "og:title"})
    title = (og_title.get("content") if og_title else None) or (
        soup.title.get_text() if soup.title else ""
    )
    wanted = clean(title).lower()
    if len(wanted) >= 15:
        by_title = [
            item for item in items
            if isinstance(item.get("headline"), str)
            and len(headline := clean(item["headline"]).lower()) >= 15
            and (wanted.startswith(headline) or headline.startswith(wanted))
        ]
        if by_title:
            return by_title
    return items


def flag(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
        return value.strip().lower() == "true"
    return None


def structured(soup, base):
    result = {
        "body": "", "free": None, "selectors": [], "authors": [], "image": None,
        "intro": "", "updates": [],
    }
    for item in main_items(ld_items(soup), soup, base):
        kinds = item.get("@type")
        kinds = kinds if isinstance(kinds, list) else [kinds]
        if any(str(k).lower() == "liveblogposting" for k in kinds if k):
            live_updates(item, result)
        body = item.get("articleBody")
        if isinstance(body, str) and len(body) > len(result["body"]):
            result["body"] = entities.unescape(body)
        free = flag(item.get("isAccessibleForFree"))
        if free is not None and result["free"] is not False:
            result["free"] = free
        parts = item.get("hasPart")
        for part in parts if isinstance(parts, list) else [parts]:
            if isinstance(part, dict) and flag(part.get("isAccessibleForFree")) is False:
                result["free"] = False
                selector = part.get("cssSelector")
                if isinstance(selector, str) and len(selector) < 100:
                    result["selectors"].append(selector)
        authors = item.get("author")
        for author in authors if isinstance(authors, list) else [authors]:
            name = author.get("name") if isinstance(author, dict) else author
            if isinstance(name, str) and clean(name) and clean(name) not in result["authors"]:
                result["authors"].append(clean(name)[:120])
        image = item.get("image")
        if isinstance(image, list) and image:
            image = image[0]
        if isinstance(image, dict):
            image = image.get("url") or image.get("contentUrl")
        if isinstance(image, str) and not result["image"]:
            result["image"] = image_url(image, base)
    if not result["image"]:
        for attr, key in (
            ("property", "og:image:secure_url"),
            ("property", "og:image"),
            ("name", "twitter:image"),
            ("name", "twitter:image:src"),
        ):
            meta = soup.find("meta", attrs={attr: key})
            content = meta.get("content") if meta else None
            found = image_url(content, base) if content else None
            if found:
                result["image"] = found
                break
    return result


def live_updates(item, result):
    """The updates of a JSON-LD LiveBlogPosting: time, headline and text of each one."""
    updates = item.get("liveBlogUpdate")
    updates = updates if isinstance(updates, list) else [updates]
    found = []
    for update in updates[:MAX_LIVE_SCAN]:
        if not isinstance(update, dict):
            continue
        headline = update.get("headline")
        body = update.get("articleBody")
        headline = clean(entities.unescape(headline)) if isinstance(headline, str) else ""
        body = entities.unescape(body) if isinstance(body, str) else ""
        if not headline and not clean(body):
            continue
        found.append({
            "at": iso_time(update.get("datePublished") or update.get("dateCreated")),
            "headline": headline[:300],
            "body": body,
        })
    found = newest_first(found)[:MAX_LIVE_UPDATES]
    if len(found) > len(result["updates"]):
        result["updates"] = found
        description = item.get("description")
        if isinstance(description, str):
            result["intro"] = clean(entities.unescape(description))[:1500]


def newest_first(updates):
    """Newest update first, before anything is cut off.

    Some sites list a liveblog oldest first; cutting at the first 150 (or at the block and
    word limits) would then drop exactly the latest updates. With a time on every update the
    times decide (ties keep the site order); otherwise mostly rising times mean oldest first.
    """
    times = [datetime.fromisoformat(update["at"]) if update["at"] else None for update in updates]
    if updates and all(times):
        order = sorted(range(len(updates)), key=lambda i: times[i], reverse=True)
        # sorted() is stable, but reverse=True keeps ties in their original order as well.
        return [updates[i] for i in order]
    known = [time for time in times if time]
    rising = sum(1 for a, b in zip(known, known[1:], strict=False) if b > a)
    falling = sum(1 for a, b in zip(known, known[1:], strict=False) if b < a)
    return list(reversed(updates)) if rising > falling else updates


def candidate_score(node):
    label = " ".join([*(node.get("class") or []), node.get("id") or ""])
    score = 0.0
    if node.name == "article":
        score += 15
    if label and POSITIVE.search(label):
        score += 10
    if label and NEGATIVE.search(label):
        score -= 25
    return score


def best_container(soup):
    """The element that holds most long paragraphs, counted up to six levels up."""
    scores = {}
    for p in soup.find_all("p"):
        if any(ancestor.name in DROP or negative(ancestor) for ancestor in (p, *p.parents)):
            continue
        text = text_of(p)
        if len(text) < 25:
            continue
        points = 1 + text.count(",") + min(len(text) / 100, 3)
        node, level = p.parent, 0
        while isinstance(node, Tag) and node.name not in {"body", "html", "[document]"}:
            if id(node) not in scores:
                scores[id(node)] = [candidate_score(node), node]
            scores[id(node)][0] += points / (level + 1)
            level += 1
            if level > 5:
                break
            node = node.parent
    if not scores:
        return None
    return max(scores.values(), key=lambda item: item[0])[1]


def link_density(node, text):
    if not text:
        return 0.0
    linked = sum(len(text_of(a)) for a in node.find_all("a"))
    return linked / max(len(text), 1)


def negative(node):
    label = " ".join([*(node.get("class") or []), node.get("id") or ""])
    if label and NEGATIVE.search(label) and not POSITIVE.search(label):
        return True
    if node.get("hidden") is not None or node.get("aria-hidden") == "true":
        return True
    style = (node.get("style") or "").replace(" ", "").lower()
    return "display:none" in style


def leading_time(node):
    """A time stamp in its own element at the start of a paragraph or heading, or None."""
    for item in node.children:
        if isinstance(item, NavigableString):
            if str(item).strip():
                return None
            continue
        if not isinstance(item, Tag):
            continue
        if item.name == "time" or TIME_ONLY.match(text_of(item)):
            return item
        inner = item.find("time")
        if inner is not None and text_of(item) == text_of(inner):
            return inner
        return None
    return None


class Builder:
    def __init__(self, base, times=False):
        self.base = base
        self.times = times  # turn time stamps into time blocks (liveblog updates)
        self.blocks = []
        self.words = 0
        self.images = 0
        self.seen_images = set()
        self.stopped = False

    def updates(self):
        return sum(1 for block in self.blocks if block["type"] == "time")

    def add_time(self, text="", at=None):
        text = clean(text)[:40]
        if self.full() or not (text or at):
            return
        block = {"type": "time", "text": text}
        if at:
            block["at"] = at
        if self.blocks and self.blocks[-1]["type"] == "time":
            # Two stamps in a row (date and time): one update, keep the most precise one.
            self.blocks[-1] = {**self.blocks[-1], **{k: v for k, v in block.items() if v}}
            return
        self.blocks.append(block)

    def add_time_element(self, element):
        at = iso_time(element.get("datetime")) if element.name == "time" else None
        self.add_time(text_of(element), at)

    def split_time(self, node, text):
        """In liveblog mode: a leading time stamp becomes a time block; the rest is returned."""
        if not self.times:
            return text
        if TIME_ONLY.match(text):
            stamp = node.find("time")
            self.add_time(text, iso_time(stamp.get("datetime")) if stamp is not None else None)
            return ""
        stamp = leading_time(node)
        if stamp is None:
            return text
        self.add_time_element(stamp)
        return text.removeprefix(text_of(stamp)).lstrip(" |-\u2013\u2014\u00b7\u2022:")

    def full(self):
        return self.stopped or len(self.blocks) >= MAX_BLOCKS or self.words >= MAX_WORDS

    def add_text(self, kind, text):
        text = clean(text)
        if not text or self.full():
            return
        if kind == "p" and BOILERPLATE.match(text) and len(text) < 160:
            return
        if self.blocks and self.blocks[-1].get("text") == text:
            return
        # A very long paragraph is split, not cut: every word that counts is also shown.
        for part in split_long(text):
            if len(self.blocks) >= MAX_BLOCKS:
                self.stopped = True
                return
            self.blocks.append({"type": kind, "text": part})
            self.words += words_in(part)

    def add_image(self, img, caption="", picture=None):
        has_caption = bool(clean(caption))
        if self.full() or tiny(img, has_caption=has_caption):
            return
        src = best_src(img, self.base, picture=picture)
        if not src:
            return
        alt = img.get("alt") if img is not None else ""
        block = {"type": "img", "src": src, "caption": clean(caption or alt or "")[:500]}
        if self.blocks and self.blocks[-1]["type"] == "img":
            merged = merge_image_variants(self.blocks[-1], block)
            if merged:
                if has_caption:
                    merged["caption"] = block["caption"]
                self.blocks[-1] = merged
                self.seen_images.add(src)
                return
        if self.images >= MAX_IMAGES or src in self.seen_images:
            return
        self.seen_images.add(src)
        self.images += 1
        self.blocks.append(block)

    def walk(self, node):
        for child in list(node.children):
            if self.full():
                return
            if not isinstance(child, Tag):
                continue
            name = child.name
            if name in DROP or negative(child):
                continue
            if name == "time" and self.times:
                self.add_time_element(child)
            elif name in HEADINGS:
                text = text_of(child)
                if STOP.match(text):
                    self.stopped = True
                    return
                text = self.split_time(child, text)
                if text and len(text) < 300:
                    self.blocks.append({"type": "h", "text": text})
                    self.words += words_in(text)
            elif name == "p":
                picture = child.find("picture")
                img = picture.find("img") if picture is not None else child.find("img")
                text = text_of(child)
                if (img is not None or picture is not None) and len(text) < 3:
                    self.add_image(img, picture=picture)
                else:
                    text = self.split_time(child, text)
                    if text and link_density(child, text) < 0.6:
                        self.add_text("p", text)
                    if img is not None or picture is not None:
                        self.add_image(img, picture=picture)
            elif name == "blockquote":
                text = text_of(child)
                if text and len(text) < 3000:
                    self.add_text("quote", text)
            elif name in {"ul", "ol"} and self.times and any(
                li.find(["time", "p", *HEADINGS]) is not None
                for li in child.find_all("li", recursive=False)
            ):
                # A liveblog that lists its updates as list items with their own paragraphs.
                for li in child.find_all("li", recursive=False):
                    self.walk(li)
            elif name in {"ul", "ol"}:
                items = []
                for li in child.find_all("li", recursive=False):
                    text = text_of(li)
                    if text and link_density(li, text) < 0.5:
                        items.append(text[:LIST_ITEM_CHARS])
                # A long list continues in further blocks of 60; words count what is shown.
                for start in range(0, len(items), LIST_ITEMS):
                    if self.full():
                        break
                    part = items[start : start + LIST_ITEMS]
                    self.blocks.append({"type": "list", "ordered": name == "ol", "items": part})
                    self.words += sum(words_in(i) for i in part)
            elif name == "figure":
                picture = child.find("picture")
                img = picture.find("img") if picture is not None else child.find("img")
                caption = child.find("figcaption")
                if img is not None or picture is not None:
                    self.add_image(img, text_of(caption) if caption else "", picture=picture)
            elif name == "img":
                self.add_image(child)
            elif name == "picture":
                self.add_image(child.find("img"), picture=child)
            elif name in {"div", "span", "section"} and child.find(BLOCK_TAGS) is None:
                # A text block without <p> (some sites put the lead in a plain div).
                text = self.split_time(child, text_of(child))
                if len(text) >= 25 and link_density(child, text) < 0.6:
                    self.add_text("p", text)
            else:
                self.walk(child)


PARAGRAPH_CHARS = 6000
LIST_ITEMS = 60
LIST_ITEM_CHARS = 1500


def split_long(text, limit=PARAGRAPH_CHARS):
    """Pieces of at most ``limit`` characters, cut after a sentence or else at a space."""
    parts = []
    while len(text) > limit:
        window = text[:limit]
        cut = max(window.rfind(". "), window.rfind("? "), window.rfind("! "))
        cut = cut + 1 if cut >= limit // 2 else window.rfind(" ")
        if cut <= 0:
            cut = limit
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        parts.append(text)
    return parts


def split_body(text):
    """JSON-LD articleBody as paragraphs: blank lines or newlines, else about 3 sentences."""
    text = (text or "").replace("\r", "")
    parts = [clean(p) for p in re.split(r"\n+", text) if clean(p)]
    if len(parts) > 1:
        return parts
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9‘“'\"])", clean(text))
    chunks, current = [], []
    for sentence in sentences:
        current.append(sentence)
        if len(current) >= 3:
            chunks.append(" ".join(current))
            current = []
    if current:
        chunks.append(" ".join(current))
    return chunks


def extract(html, base_url="", selectors=()):
    """Blocks and facts of the article in ``html`` (str or bytes)."""
    if isinstance(html, bytes):
        html = html[:MAX_HTML].decode("utf-8", errors="replace")
    soup = BeautifulSoup(html[:MAX_HTML], "html.parser")
    data = structured(soup, base_url)
    for tag in soup.find_all(["script", "style", "noscript", "template", "svg"]):
        tag.decompose()
    container = None
    for selector in selectors:
        try:
            matches = soup.select(selector)
        except Exception:  # noqa: BLE001  (a selector the parser does not understand)
            continue
        # At least one real block of text; then short in-between paragraphs (a closing line,
        # a one-sentence quote) are kept too instead of silently disappearing.
        good = [m for m in matches if not negative(m) and text_of(m)]
        if any(len(text_of(m)) >= 80 for m in good):
            if len(good) == 1:
                container = good[0]
            else:
                container = soup.new_tag("div")
                for match in good:
                    container.append(match.extract())
            break
    if container is None:
        container = best_container(soup)
    builder = Builder(base_url, times=True)
    if container is not None:
        builder.walk(container)
    if builder.updates() < LIVE_MIN_UPDATES:
        # Not a liveblog page: the ordinary walk, without time blocks.
        builder = Builder(base_url)
        if container is not None:
            builder.walk(container)
    body_words = words_in(data["body"])
    if body_words >= 60 and builder.words < 0.7 * body_words and not builder.updates():
        builder = Builder(base_url)
        for paragraph in split_body(data["body"]):
            builder.add_text("p", paragraph)
    if len(data["updates"]) >= max(2, builder.updates() + 1):
        builder = live_builder(data, base_url)
    return Extracted(
        blocks=builder.blocks,
        words=builder.words,
        free=data["free"],
        paywall_selectors=data["selectors"],
        authors=data["authors"],
        image=data["image"],
    )


def live_builder(data, base_url):
    """Blocks from JSON-LD liveblog updates: the intro, then time, headline and text each."""
    builder = Builder(base_url, times=True)
    if data["intro"]:
        builder.add_text("p", data["intro"])
    for update in data["updates"]:
        if builder.full():
            break
        # Every update starts with a time block, also when the page gives no time.
        builder.blocks.append(
            {"type": "time", "text": "", **({"at": update["at"]} if update["at"] else {})}
        )
        if update["headline"]:
            builder.blocks.append({"type": "h", "text": update["headline"]})
            builder.words += words_in(update["headline"])
        for paragraph in split_body(update["body"])[:20]:
            builder.add_text("p", paragraph)
    return builder


def minutes(words):
    """Reading time at about 220 words a minute, at least one minute."""
    return max(1, round((words or 0) / 220))
