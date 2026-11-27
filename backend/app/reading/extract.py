"""Article text from a news page, as safe structured blocks (never HTML).

The result is a list of blocks with plain text only::

    {"type": "p", "text": "..."}            paragraph
    {"type": "h", "text": "..."}            intermediate heading
    {"type": "quote", "text": "..."}        quote
    {"type": "list", "ordered": False, "items": ["...", "..."]}
    {"type": "img", "src": "https://...", "caption": "..."}

Scripts, styles, forms, embeds, trackers and attributes never get through: only text and
an https image address are kept, and the page renders these as text nodes. The article
container comes from the publisher adapter (CSS selectors) or, failing that, from a small
readability-style score (where do the long paragraphs sit?). When the page carries
structured data (JSON-LD ``articleBody``) with clearly more text, that wins.
"""

import html as entities
import json
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, NavigableString, Tag

from app.reading import net
from app.reading import text as reading_text

MAX_HTML = 3_000_000
MAX_BLOCKS = 400
MAX_WORDS = 30_000
MAX_IMAGES = 12
IMAGE_TRACKING_PARAM = re.compile(r"^(tracker|tracking|cb|cachebust|rand|_)$", re.I)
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


def flag(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
        return value.strip().lower() == "true"
    return None


def structured(soup, base):
    result = {"body": "", "free": None, "selectors": [], "authors": [], "image": None}
    for item in ld_items(soup):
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


class Builder:
    def __init__(self, base):
        self.base = base
        self.blocks = []
        self.words = 0
        self.images = 0
        self.seen_images = set()
        self.stopped = False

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
        self.blocks.append({"type": kind, "text": text[:6000]})
        self.words += words_in(text)

    def add_image(self, img, caption="", picture=None):
        has_caption = bool(clean(caption))
        if self.images >= MAX_IMAGES or self.full() or tiny(img, has_caption=has_caption):
            return
        src = best_src(img, self.base, picture=picture)
        if not src or src in self.seen_images:
            return
        self.seen_images.add(src)
        self.images += 1
        alt = img.get("alt") if img is not None else ""
        text_caption = clean(caption or alt or "")[:500]
        self.blocks.append({"type": "img", "src": src, "caption": text_caption})

    def walk(self, node):
        for child in list(node.children):
            if self.full():
                return
            if not isinstance(child, Tag):
                continue
            name = child.name
            if name in DROP or negative(child):
                continue
            if name in HEADINGS:
                text = text_of(child)
                if STOP.match(text):
                    self.stopped = True
                    return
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
                    if text and link_density(child, text) < 0.6:
                        self.add_text("p", text)
                    if img is not None or picture is not None:
                        self.add_image(img, picture=picture)
            elif name == "blockquote":
                text = text_of(child)
                if text and len(text) < 3000:
                    self.add_text("quote", text)
            elif name in {"ul", "ol"}:
                items = []
                for li in child.find_all("li", recursive=False):
                    text = text_of(li)
                    if text and link_density(li, text) < 0.5:
                        items.append(text[:1500])
                if items:
                    self.blocks.append(
                        {"type": "list", "ordered": name == "ol", "items": items[:60]}
                    )
                    self.words += sum(words_in(i) for i in items)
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
                text = text_of(child)
                if len(text) >= 25 and link_density(child, text) < 0.6:
                    self.add_text("p", text)
            else:
                self.walk(child)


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
        good = [m for m in matches if not negative(m) and len(text_of(m)) >= 80]
        if good:
            if len(good) == 1:
                container = good[0]
            else:
                container = soup.new_tag("div")
                for match in good:
                    container.append(match.extract())
            break
    if container is None:
        container = best_container(soup)
    builder = Builder(base_url)
    if container is not None:
        builder.walk(container)
    body_words = words_in(data["body"])
    if body_words >= 60 and builder.words < 0.7 * body_words:
        builder = Builder(base_url)
        for paragraph in split_body(data["body"]):
            builder.add_text("p", paragraph)
    return Extracted(
        blocks=builder.blocks,
        words=builder.words,
        free=data["free"],
        paywall_selectors=data["selectors"],
        authors=data["authors"],
        image=data["image"],
    )


def minutes(words):
    """Reading time at about 220 words a minute, at least one minute."""
    return max(1, round((words or 0) / 220))
