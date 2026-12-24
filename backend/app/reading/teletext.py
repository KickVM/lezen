"""NOS Teletekst as a source: headlines from the public page data the NOS site itself uses.

Teletekst has no RSS. Page 101 lists the main headlines with their page numbers; each news
page has the full headline and a short text. Lezen keeps the headline and the first lines as
intro and links to the page on nos.nl/teletekst. A page number is reused for a new story
later, so the identity of an item is the page number plus its headline.
"""

import html
import json
import re
from itertools import chain
from urllib.parse import urlsplit

from app.reading import net
from app.reading.feeds import FeedError
from app.reading.text import fold

BASE = "https://teletekst-data.nos.nl/json/"
INDEX = "101"
MAX_PAGES = 12
GRAPHICS = re.compile("[-]")  # mosaic graphics in the private use area
HEADLINE = re.compile(r"^\s*(.+?)[\s.]*\s(\d{3})\s*$")
BRIEF_LIMIT = 360
BRIEF_SENTENCES = 4
BRIEF_PARAGRAPHS = 2
SENTENCE_END = re.compile(r"[.!?…][\"'”’)]*\s+(?=[\"'“‘(]?[A-Z0-9])")
ABBREVIATIONS = {"dr", "mr", "ir", "prof", "drs", "nr", "st", "bijv", "enz", "o.a", "m.b.t", "vs"}


def page_text(content):
    text = html.unescape(re.sub(r"<[^>]+>", "", content or ""))
    return GRAPHICS.sub("", text)


def page(number, download):
    result = download(BASE + number, accept="application/json")
    try:
        data = json.loads((result.body or b"").decode("utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("content"), str):
            raise ValueError()
        return data
    except (ValueError, UnicodeError):
        raise FeedError("invalid") from None


def headlines(content):
    """[(short headline, page number)] from the index page, in order."""
    result = []
    for line in page_text(content).splitlines():
        match = HEADLINE.match(line)
        if not match or "teletekst" in line.lower():
            continue
        title, number = match[1].strip(" ."), match[2]
        if 100 < int(number) < 200 and len(title) >= 8 and number not in [n for _, n in result]:
            result.append((title, number))
    return result


def article_number(url):
    parts = urlsplit(url)
    if parts.hostname == "nos.nl" and parts.path == "/teletekst":
        if re.fullmatch(r"1\d{2}", parts.fragment):
            return parts.fragment
    return None


def story(content, *, shorten=True):
    """Return the headline and body (shortened for feed previews)."""
    lines = [line.strip() for line in page_text(content).splitlines()]
    lines = [line for line in lines if line and "NOS Teletekst" not in line]
    if not lines:
        return "", ""
    title = lines[0]
    body = []
    for line in lines[1:]:
        if re.fullmatch(r"[a-z]+(\s{2,}[a-z]+){2,}", line):
            break  # the footer with section links: "nieuws  binnenland  buitenland"
        body.append(line)
    intro = re.sub(r"\s+", " ", " ".join(body))
    intro = re.sub(r"([.,:;])(?=[A-Za-z])", r"\1 ", intro).strip()
    if shorten and len(intro) > 280:
        intro = intro[:280].rsplit(" ", 1)[0] + "…"
    return title, intro


def fetch(download=None, now=None):
    """Teletekst headlines as feed items (with an identity key, see the module doc)."""
    download = download or net.download
    index = page(INDEX, download)
    items = []
    for position, (short, number) in enumerate(headlines(index["content"])[:MAX_PAGES]):
        title, intro, provisional = short, "", True
        try:
            title, intro = story(page(number, download)["content"])
            title, provisional = title or short, not title
        except (net.FetchError, FeedError):
            pass
        items.append(
            {
                "url": f"https://nos.nl/teletekst#{number}",
                # The index headline is always there, also when the page itself was briefly
                # unreachable: the same story keeps one identity and its title is corrected
                # in the next round. A new headline on the same page number is a new story.
                "key": f"teletekst:{number}:{short.lower()}",
                # The identity used before (full page headline): an article saved under it is
                # taken over instead of saved a second time.
                "legacy_key": f"teletekst:{number}:{title.lower()}",
                # Page unreachable: only the index headline, which must not replace a stored title.
                "provisional": provisional,
                "title": title[:500],
                "summary": intro,
                "author": "",
                "categories": [],
                "published_at": now,
                "image_url": None,
                "position": position,
            }
        )
    if not items:
        raise FeedError("invalid")
    return items


def sentences(text):
    """Split on a sentence end followed by a capital; initials and abbreviations stay together."""
    result, start = [], 0
    for match in SENTENCE_END.finditer(text):
        # The sentence ends after its closing quote or bracket, not right after the full stop.
        end = match.start() + len(match.group(0).rstrip())
        before = text[start:end]
        last = before.rsplit(" ", 1)[-1].rstrip(".!?…\"'”’)").lower()
        if match.group(0)[0] == "." and (len(last) == 1 or last in ABBREVIATIONS):
            continue
        result.append(before.strip())
        start = match.end()
    if text[start:].strip():
        result.append(text[start:].strip())
    return result


def strip_title(text, titles):
    """Remove a repeat of a headline at the start of the text."""
    for title in sorted((t for t in titles if t), key=len, reverse=True):
        folded, wanted = fold(text), fold(title).strip(" .:-–…")
        if wanted and folded.startswith(wanted) and len(folded) == len(text):
            rest = text[len(wanted) :]
            if not rest or not rest[0].isalnum():
                remainder = re.sub(r"^[\s.:;,\-–—…]+", "", rest).strip()
                # A lowercase continuation means the headline was only the start of a sentence.
                return text if remainder[:1].islower() else remainder
    return text


def shorten(text, limit=BRIEF_LIMIT, max_sentences=BRIEF_SENTENCES):
    """At most a few short sentences, ending on a sentence boundary (or a word, with …)."""
    chosen = []
    for sentence in sentences(text):
        candidate = " ".join(chosen + [sentence])
        if chosen and (len(candidate) > limit or len(chosen) >= max_sentences):
            break
        chosen.append(sentence)
        if len(candidate) > limit:
            break
    result = " ".join(chosen)
    if len(result) > limit:
        result = result[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:.-– ") + "…"
    return result


def body_text(article, body_getter):
    """The first one or two text paragraphs of a full text (empty when there is none)."""
    if getattr(article, "body_status", None) != "full":
        return ""
    if body_getter is None:
        from app.reading import fulltext  # imported late: fulltext imports this module

        body_getter = fulltext.body_of
    paragraphs = []
    for block in body_getter(article) or []:
        if not isinstance(block, dict) or block.get("type") != "p":
            continue
        text = re.sub(r"\s+", " ", str(block.get("text") or "")).strip()
        if len(text) >= 40:
            paragraphs.append(text)
        if len(paragraphs) >= BRIEF_PARAGRAPHS:
            break
    return " ".join(paragraphs)


def teletext_brief(articles, lead, *, body_getter=None):
    """A short Dutch summary of a story: the intro, else an intro of another article of the
    story, else the first paragraphs of the full text. Empty when there is nothing to show."""
    members = [lead] + [a for a in articles if a is not lead]
    titles = [a.title for a in members]
    candidates = chain(
        (a.summary for a in members), (body_text(a, body_getter) for a in members)
    )
    for candidate in candidates:
        text = strip_title(re.sub(r"\s+", " ", html.unescape(candidate or "")).strip(), titles)
        if len(text) >= 20:
            return shorten(text)
    return ""
