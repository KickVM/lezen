"""Text helpers for Lezen: clean addresses, plain text, title words and story matching."""

import hashlib
import html
import re
import unicodedata
from functools import lru_cache
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.reading.catalog import CATALOG, host_of

# Query parameters that only track where a click came from.
TRACKING = re.compile(
    r"^(utm_.*|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|mkt_tok|_hsenc|_hsmi|xtor|"
    r"at_.*|cmpid|ref|referrer|source|src|share|s_cid|ocid|sh|syn-.*|smid|smtyp|"
    r"partner|campaign|context|traffic_source|ito|wt_mc|wt\..*|dm_i|cid|sc|op|pk_.*|"
    r"piano.*|vero_.*|ns_.*|_ga|_gl|yclid|igshid|ved|ei|amp)$",
    re.I,
)
STOPWORDS = set(
    """
    de het een en in van op te dat die is voor met niet aan als zijn er maar om ook dan
    naar bij nog wel uit door over tot je ze wat zo kan hij zij we wij jij u hun haar
    meer al worden wordt werd waren was heeft hebben had moet moeten kunnen zal zullen
    na of dit deze geen wie waar hoe waarom toch nu weer heel veel zeer onder tegen
    zonder tussen sinds vanaf per via eens alles iets niets iemand ons onze mijn jouw
    hier daar wordt toe welke zich jaar jaren dag week maand nieuwe nieuw grote groot
    the a an and or of to in on for with at by from as is are was were be been has
    have had it its this that these those not but over after into about up out new
    says said will would can could may more than his her their they he she we you
    live update updates video foto fotos podcast column opinie analyse interview
    """.split()
)
# Section-like labels and everyday news words that say nothing about one subject. They are never
# a learned topic. Common place names can still be selected explicitly (see topic_choices).
COMMON_PLACES = {
    "nederland", "holland", "europa", "amsterdam", "rotterdam", "utrecht", "haag", "brussel"
}
GENERIC_TOPICS = set(
    """
    nieuws algemeen binnenland buitenland economie politiek sport opinie achtergrond onderzoek
    voorpagina home homepage top headlines frontpage teletekst ai
    nederlandse nederlanders europese wereld wereldwijd
    kabinet regering minister ministers kamer tweede eerste laatste nieuwe grote kleine eigen
    alleen steeds tijdens tussen tegen zonder binnen buiten verder terug samen volgens blijkt
    blijft krijgt krijgen maakt maken komt komen staat staan vindt vinden zegt zeggen wordt
    worden moeten kunnen zullen hebben waren vandaag gisteren morgen vorige volgende weken
    maanden jaren miljoen miljard procent mensen kinderen jongeren vrouwen mannen burgers
    bedrijf bedrijven landen steden regio cijfers rapport plannen regels vragen probleem
    problemen gevolg gevolgen prijzen kosten zaken manier moment reden delen slachtoffers
    politie rechter rechtbank bewaker bewakers autoriteiten betrokkenen woordvoerder
    woordvoerders functionaris functionarissen bronnen berichten melding meldingen
    world people years report could would should first still under other about after their
    there where which while
    """.split()
) | COMMON_PLACES
GENERIC_PATH = {
    "nieuws",
    "news",
    "artikel",
    "artikelen",
    "article",
    "articles",
    "l",
    "a",
    "p",
    "content",
    "story",
    "stories",
    "s",
    "uk",
    "us",
    "international",
    "nl",
    "en",
    "www",
    "amp",
    "index",
    "home",
}
LONG_SECTIONS = (
    "opinie",
    "opinion",
    "commentisfree",
    "achtergrond",
    "analyse",
    "analysis",
    "column",
    "columns",
    "longread",
    "long read",
    "long-read",
    "interview",
    "reportage",
    "essay",
    "verdieping",
    "leaders",
    "briefing",
    "the long read",
    "onderzoek",
    "zaterdag",
    "weekend",
    "magazine",
)
LONG_PREFIXES = ("analyse", "opinie", "interview", "column", "essay", "reportage", "longread")


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0
        self.images = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "svg", "figcaption"}:
            self.hidden += 1
        if tag == "img":
            src = dict(attrs).get("src")
            if src:
                self.images.append(src)
        if tag in {"p", "br", "div", "li", "h1", "h2", "h3"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "svg", "figcaption"} and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain(value, limit=600):
    """Plain text of a feed field (HTML allowed), cut at a word boundary."""
    if not value:
        return "", []
    parser = _Text()
    try:
        parser.feed(str(value))
        parser.close()
    except Exception:  # noqa: BLE001  (odd markup: fall back to the raw text)
        parser.parts = [re.sub(r"<[^>]+>", " ", str(value))]
    text = re.sub(r"\s+", " ", html.unescape("".join(parser.parts))).strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:.-– ") + "…"
    return text, parser.images


def clean(value, limit):
    return re.sub(r"\s+", " ", html.unescape(str(value or ""))).strip()[:limit]


def safe_link(value):
    """An http(s) address without credentials, or None."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > 2048 or re.search(r"[\x00-\x20\x7f]", value):
        return None
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        return None
    if parts.username or parts.password:
        return None
    return value


def image_link(value):
    """Images are shown in the app, so only https (no mixed content, no data: URLs)."""
    value = safe_link(value)
    if value and urlsplit(value).scheme.lower() == "https":
        return value
    return None


def article_url(value, keep_query=True):
    """The address to open: fragment and tracking parameters removed."""
    value = safe_link(value)
    if not value:
        return None
    parts = urlsplit(value)
    query = (
        urlencode([(k, v) for k, v in parse_qsl(parts.query, True) if not TRACKING.match(k)])
        if keep_query
        else ""
    )
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", query, ""))


def url_key(value):
    """Same article, same key: host without www., no trailing slash, sorted parameters."""
    parts = urlsplit(value)
    host = (parts.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    path = re.sub(r"/+$", "", parts.path) or "/"
    query = urlencode(sorted(parse_qsl(parts.query, True)))
    return hashlib.sha256(f"{host}{path}?{query}".encode()).hexdigest()


def fold(value):
    """Lower case without accents ("Café" -> "cafe"). Plain ASCII, by far the most common, takes
    a fast route; short other texts (labels, terms) are cached. The result is the same."""
    value = str(value or "")
    if value.isascii():
        return value.lower()
    return _fold_cached(value) if len(value) <= 200 else _fold(value)


def _fold(value):
    value = unicodedata.normalize("NFKD", value.lower())
    return "".join(c for c in value if not unicodedata.combining(c))


_fold_cached = lru_cache(maxsize=16384)(_fold)


def words(value):
    return re.findall(r"[a-z0-9]+", fold(value))


def title_tokens(title):
    """Meaningful words of a title, used to recognise the same story at other sources."""
    return {w for w in words(title) if w not in STOPWORDS and (len(w) >= 3 or w.isdigit())}


# "in Zwolle", "bij Breda", "te Den Haag", "in Friese Noordwolde": capitalised words after a
# place preposition (up to three).
PLACE_AFTER = re.compile(
    r"\b(?:in|bij|nabij|te|near)\s+((?:[A-Z\u00c0-\u00de][\w\u00c0-\u024f'-]*\s+){0,2}"
    r"[A-Z\u00c0-\u00de][\w\u00c0-\u024f'-]+)"
)
PLACE_PREFIX = 4  # "Almere" and "Almeerse", "Utrecht" and "Utrechtse" count as one place


def title_places(title):
    """Places a title names after "in", "bij" or "te", folded: {"zwolle"}, {"den haag"}."""
    found = set()
    for match in PLACE_AFTER.finditer(title or ""):
        name = " ".join(word for word in words(match.group(1)) if word not in STOPWORDS)
        if name:
            found.add(name)
    return found


def _mentions(place, tokens):
    """Whether a title (its meaningful words) mentions a place, also in another form."""
    return any(
        word in tokens or any(token[:PLACE_PREFIX] == word[:PLACE_PREFIX] for token in tokens)
        for word in place.split() if len(word) >= 3
    )


def places_conflict(a, b, tokens_a=frozenset(), tokens_b=frozenset()):
    """Both titles name a place and neither place occurs in the other title in any form:
    "in Zwolle" against "in Breda". Kept narrow on purpose: wrongly splitting one story only
    shows it twice, but "in Almere" and "in Almeerse flat" must stay one story."""
    if not a or not b:
        return False
    words_a = set(tokens_a) | {word for place in a for word in place.split()}
    words_b = set(tokens_b) | {word for place in b for word in place.split()}
    return not any(_mentions(place, words_b) for place in a) and not any(
        _mentions(place, words_a) for place in b
    )


def template_titles(a, b, places_a, places_b):
    """The titles differ only in their places: "Trein botst op auto in Zwolle" and "... in Breda".

    Two newspapers rarely word one story identically, but a news agency describes two incidents
    with the same template. On real titles a looser place rule mostly split one story told
    differently ("in Nieuw-West" and "in Amsterdam"), so only this case counts as a conflict.
    """
    places = (places_a or set()) | (places_b or set())
    place_words = {word for place in places for word in place.split()}
    return bool(a ^ b) and (a ^ b) <= place_words


def story_match(a, b, places_a=None, places_b=None):
    """How well two titles match as one story: (shared words, overlap ratio), or None.

    Enough shared meaningful words, and the titles do not name two different places: the same
    kind of accident in Zwolle and in Breda are two stories.
    """
    if not a or not b:
        return None
    shared = len(a & b)
    ratio = shared / min(len(a), len(b))
    if not ((shared >= 3 and ratio >= 0.6) or (shared >= 4 and ratio >= 0.5)):
        return None
    if places_conflict(places_a, places_b, a, b) and template_titles(a, b, places_a, places_b):
        return None
    return shared, ratio


def same_story(a, b, places_a=None, places_b=None):
    """Two titles are about the same story when enough meaningful words overlap."""
    return story_match(a, b, places_a, places_b) is not None


def section_from_url(url):
    parts = [p for p in urlsplit(url).path.split("/") if p]
    for part in parts[:2]:
        word = part.lower()
        if word in GENERIC_PATH or not re.fullmatch(r"[a-z][a-z-]{1,40}", word):
            continue
        if "-" in word and word.count("-") > 2:
            continue  # an article slug, not a section
        return word.replace("-", " ").capitalize()
    return ""


SPORT_LABELS = {
    "sport", "sports", "sportnieuws", "voetbal", "wielrennen", "formule 1", "formule1",
    "formula 1", "formula one", "f1", "schaatsen", "tennis", "eredivisie", "football",
    "soccer", "cycling", "ice skating", "speed skating", "basketbal", "basketball",
    "hockey", "atletiek", "athletics", "motorsport", "rugby", "cricket", "golf",
}


def is_sport(*, section="", url="", labels=(), topics=(), title=""):
    """Recognise a sports section, path segment or feed category, without guessing from a title."""
    try:
        path = urlsplit(url).path
    except ValueError:
        path = ""
    if any(fold(segment) in {"sport", "sports"} for segment in path.split("/")):
        return True
    if any(" ".join(fold(label).split()) in SPORT_LABELS for label in (section, *labels)):
        return True
    # Older articles mix explicit feed categories and words extracted from the title.
    # 'sport' is reserved for a real feed label (topics_for skips it in titles).
    extracted = set(words(title)) - {"sport"}
    return any(" ".join(fold(topic).split()) in SPORT_LABELS - extracted for topic in topics)


LIVE_LABELS = {"live", "liveblog", "liveblogs", "live blog", "live updates", "live-updates"}
LIVE_SEGMENTS = {"live", "liveblog", "liveblogs", "live-blog", "live-updates", "liveupdates"}
# "live" next to these words is a concert, recording or video stream, not a liveblog.
LIVE_NOT_AFTER = {
    "muziek", "optreden", "optredens", "concert", "concerten", "album", "show", "shows", "stream",
    "streams", "versie", "uitvoering", "act", "acts", "band", "tour", "sessie", "sessies",
    "opname", "opnames", "registratie", "nation", "action", "music", "aid",
}
LIVE_NOT_BEFORE = {"muziek", "concert", "band", "kijk", "luister", "jazz", "unplugged", "word"}
LIVE_TITLE = re.compile(
    r"^\W*(?:LIVE\b|Live\s*[|:\u00b7\u2022\u2013\u2014-](?!\w)|[Ll]ive-?[Uu]pdates?\b)"
)
LIVE_TITLE_FOLDED = re.compile(r"\blive-?blogs?\b")


def _live_slug(segment):
    tokens = [t for t in re.split(r"[-_~.,+]+", segment) if t]
    for index, token in enumerate(tokens):
        if token in {"liveblog", "liveblogs", "liveupdates"}:
            return True
        if token != "live":
            continue
        after = tokens[index + 1] if index + 1 < len(tokens) else ""
        before = tokens[index - 1] if index else ""
        if after in {"blog", "blogs", "updates", "update"}:
            return True
        if after not in LIVE_NOT_AFTER and before not in LIVE_NOT_BEFORE:
            return True
    return False


def is_liveblog(*, url="", title="", section="", labels=()):
    """Recognise a liveblog by its address, title start or feed label; never by loose words.

    'Live' only counts as a path segment, a slug word (``/live-oorlog-in-...``, ``-live-``) or
    at the start of a title (``LIVE``, ``Live |``); words such as *leven*, *Oliver* or
    *live-muziek* do not make an article a liveblog.
    """
    try:
        path = fold(urlsplit(url).path)
    except ValueError:
        path = ""
    for segment in path.split("/"):
        if segment in LIVE_SEGMENTS or _live_slug(segment):
            return True
    if LIVE_TITLE.search(str(title or "")) or LIVE_TITLE_FOLDED.search(fold(title)):
        return True
    return any(" ".join(fold(label).split()) in LIVE_LABELS for label in (section, *labels))


def topics_for(title, categories):
    """Up to ten lower-case topics: the feed's own categories, then key words of the title."""
    result = ["sport"] if is_sport(labels=categories) else []
    for value in categories:
        topic = clean(value, 60).lower()
        if topic and topic not in result and len(topic) >= 2:
            result.append(topic)
        if len(result) >= 6:
            break
    for word in words(title):
        if len(result) >= 10:
            break
        if (
            word in STOPWORDS
            or word in GENERIC_TOPICS
            or len(word) < 5
            or word.isdigit()
            or word in result
        ):
            continue
        result.append(word)
    return result


TOPIC_WORD = re.compile(r"[^\W\d_]+(?:[-’'][^\W\d_]+)*")
SENTENCE_END = re.compile(r"[.!?]\s+")
CONFLICT_TOPICS = {"burgeroorlog", "staakt-het-vuren", "vredesakkoord"}


_SOURCE_LABEL_EXCEPTIONS = COMMON_PLACES | {"ai", "economie", "opinie", "politiek", "sport"}


@lru_cache(maxsize=4096)
def _source_labels(name):
    key = fold(name).strip()
    parts = words(name)
    return frozenset({key, " ".join(parts), *(word for word in parts if word not in STOPWORDS)})


_CATALOG_TOPIC_NAMES = frozenset(
    term
    for _, publisher, label, _, _, site, *_ in CATALOG
    for name in (publisher, label, host_of(site))
    for term in _source_labels(name)
    if term and term not in _SOURCE_LABEL_EXCEPTIONS
) | {"ft", "ftm", "financieele dagblad", "algemeen dagblad"}


def source_topic_names(names):
    """Names that are never a subject: catalog publishers and labels (also single words, like
    "nrc"), and the full names of your own sources.

    A single word of your own source name only counts when it is in two or more of your source
    names ("Tweakers Nieuws" and "Tweakers Reviews": "tweakers"). A custom source "Dossier
    Waterstof" no longer blocks the subject "waterstof".
    """
    return _CATALOG_TOPIC_NAMES | _own_topic_names(frozenset(names))


@lru_cache(maxsize=1024)
def _own_topic_names(names):
    found, counts = set(), {}
    for name in names:
        name = str(name or "")
        key, parts = fold(name).strip(), words(name)
        found.update({key, " ".join(parts)})
        for word in {word for word in parts if word not in STOPWORDS}:
            counts[word] = counts.get(word, 0) + 1
    found.update(word for word, count in counts.items() if count >= 2)
    return frozenset(term for term in found if term and term not in _SOURCE_LABEL_EXCEPTIONS)


def topic_choices(title, summary, topics, section, *, blocked=()):
    """Suggest up to four subjects, using the case and position of names in the text."""
    skip = STOPWORDS | (GENERIC_TOPICS - COMMON_PLACES) | {fold(section).strip()} | set(blocked)
    ranked = {}
    lead_words = {fold(match.group()) for match in TOPIC_WORD.finditer(summary or "")}

    def offer(label, priority):
        key = fold(label)
        if (
            not 2 <= len(key) <= 60 or key in skip or not words(key)
            or all(word in skip for word in words(key))
        ):
            return
        if key not in ranked or priority > ranked[key][0]:
            ranked[key] = (priority, label)

    for content, in_title in ((title, True), (summary, False)):
        for sentence in SENTENCE_END.split(content or ""):
            matches = list(TOPIC_WORD.finditer(sentence))
            index = 0
            while index < len(matches):
                match = matches[index]
                label = match.group()
                key = fold(label)
                if label[0].isupper() and key not in skip:
                    # Keep adjacent capitalised words together (e.g. Rode Kruis).
                    end = index + 1
                    while end < len(matches):
                        following = matches[end]
                        if (
                            not following.group()[0].isupper()
                            or fold(following.group()) in skip
                            or sentence[matches[end - 1].end() : following.start()] != " "
                        ):
                            break
                        end += 1
                    if end > index + 1:
                        label = sentence[match.start() : matches[end - 1].end()]
                    # At a sentence start, an initial capital alone is weak evidence.
                    clear_name = (
                        index > 0
                        or end > index + 1
                        or label.isupper()
                        or key in COMMON_PLACES
                        or key.endswith("-oorlog")
                        or (in_title and key in lead_words)
                        or sentence[match.end():].startswith(":")
                    )
                    offer(label, (5 if clear_name else 2) + in_title)
                    index = end
                    continue
                if key in CONFLICT_TOPICS or key.endswith("-oorlog"):
                    offer(label, 4)
                elif in_title and len(key) >= 5:
                    offer(key, 1)
                index += 1

    for topic in topics or []:
        offer(str(topic).strip(), 2)
    return [label for _, label in sorted(ranked.values(), key=lambda item: -item[0])[:4]]


def is_long_read(section, categories, title):
    labels = [fold(section)] + [fold(c) for c in categories[:8]]
    if any(label.strip() in LONG_SECTIONS for label in labels if label):
        return True
    first = fold(title).split(":", 1)
    return len(first) == 2 and first[0].strip() in LONG_PREFIXES


@lru_cache(maxsize=8192)
def _term_pattern(term):
    """The compiled pattern for one user term (cached: ranking checks the same few terms
    against hundreds of stories)."""
    term = fold(term).strip()
    if not term:
        return None
    return re.compile(r"\b" + re.escape(term) + (r"" if len(term) >= 5 else r"\b"))


def term_matches(term, haystack):
    """A user term in folded text: whole words, or a word start for longer terms."""
    pattern = _term_pattern(str(term))
    return pattern is not None and pattern.search(haystack) is not None
