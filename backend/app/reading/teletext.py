"""NOS Teletekst as a source: headlines from the public page data the NOS site itself uses.

Teletekst has no RSS. Page 101 lists the main headlines with their page numbers; each news
page has the full headline and a short text. Lezen keeps the headline and the first lines as
intro and links to the page on nos.nl/teletekst. A page number is reused for a new story
later, so the identity of an item is the page number plus its headline.
"""

import html
import json
import re
from urllib.parse import urlsplit

from app.reading import net
from app.reading.feeds import FeedError

BASE = "https://teletekst-data.nos.nl/json/"
INDEX = "101"
MAX_PAGES = 12
GRAPHICS = re.compile("[-]")  # mosaic graphics in the private use area
HEADLINE = re.compile(r"^\s*(.+?)[\s.]*\s(\d{3})\s*$")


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
        title, intro = short, ""
        try:
            title, intro = story(page(number, download)["content"])
            title = title or short
        except (net.FetchError, FeedError):
            pass
        items.append(
            {
                "url": f"https://nos.nl/teletekst#{number}",
                "key": f"teletekst:{number}:{title.lower()}",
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
