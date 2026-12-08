"""The owner's newspapers and news sites with their public feeds (checked 2026-11-24).

Only feeds the publisher offers openly are listed. Lezen reads titles and intros from these
feeds; the article itself opens on the publisher's site, where the owner is logged in with
their own subscription. ``subscribed`` is the default for "Ik heb een abonnement" (the paid
subscriptions of the owner). Other sources: "Eigen feed of site toevoegen".
"""

from urllib.parse import urlsplit

FEED = "feed"
TELETEXT = "teletext"

CATALOG = [
    # key, publisher, name, feed address, section label, site, subscribed, kind
    # ---------- Paid subscriptions ----------
    (
        "ft",
        "Financial Times",
        "Financial Times",
        "https://www.ft.com/rss/home/international",
        "",
        "https://www.ft.com",
        True,
        FEED,
    ),
    ("fd", "FD", "Het Financieele Dagblad", "https://fd.nl/?rss", "", "https://fd.nl", True, FEED),
    (
        "ftm",
        "Follow the Money",
        "Follow the Money",
        "https://www.ftm.nl/feed/",
        "Onderzoek",
        "https://www.ftm.nl",
        True,
        FEED,
    ),
    (
        "volkskrant",
        "de Volkskrant",
        "de Volkskrant",
        "https://www.volkskrant.nl/voorpagina/rss.xml",
        "Voorpagina",
        "https://www.volkskrant.nl",
        True,
        FEED,
    ),
    (
        "volkskrant-achtergrond",
        "de Volkskrant",
        "de Volkskrant Nieuws & achtergrond",
        "https://www.volkskrant.nl/nieuws-achtergrond/rss.xml",
        "Achtergrond",
        "https://www.volkskrant.nl",
        True,
        FEED,
    ),
    (
        "volkskrant-opinie",
        "de Volkskrant",
        "de Volkskrant Opinie",
        "https://www.volkskrant.nl/opinie/rss.xml",
        "Opinie",
        "https://www.volkskrant.nl",
        True,
        FEED,
    ),
    (
        "volkskrant-economie",
        "de Volkskrant",
        "de Volkskrant Economie",
        "https://www.volkskrant.nl/economie/rss.xml",
        "Economie",
        "https://www.volkskrant.nl",
        True,
        FEED,
    ),
    (
        "ad",
        "AD",
        "AD",
        "https://www.ad.nl/home/rss.xml",
        "Voorpagina",
        "https://www.ad.nl",
        True,
        FEED,
    ),
    # ---------- Free ----------
    (
        "at5",
        "AT5",
        "AT5",
        "https://rss.at5.nl/rss",
        "Amsterdam",
        "https://www.at5.nl",
        False,
        FEED,
    ),
    (
        "nos",
        "NOS",
        "NOS Nieuws",
        "https://feeds.nos.nl/nosnieuwsalgemeen",
        "",
        "https://nos.nl",
        False,
        FEED,
    ),
    (
        "nos-binnenland",
        "NOS",
        "NOS Binnenland",
        "https://feeds.nos.nl/nosnieuwsbinnenland",
        "Binnenland",
        "https://nos.nl",
        False,
        FEED,
    ),
    (
        "nos-buitenland",
        "NOS",
        "NOS Buitenland",
        "https://feeds.nos.nl/nosnieuwsbuitenland",
        "Buitenland",
        "https://nos.nl",
        False,
        FEED,
    ),
    (
        "nos-economie",
        "NOS",
        "NOS Economie",
        "https://feeds.nos.nl/nosnieuwseconomie",
        "Economie",
        "https://nos.nl",
        False,
        FEED,
    ),
    (
        "nos-politiek",
        "NOS",
        "NOS Politiek",
        "https://feeds.nos.nl/nosnieuwspolitiek",
        "Politiek",
        "https://nos.nl",
        False,
        FEED,
    ),
    (
        "nos-teletekst",
        "NOS",
        "NOS Teletekst",
        "https://teletekst-data.nos.nl/json/101",
        "Teletekst",
        "https://nos.nl/teletekst",
        False,
        TELETEXT,
    ),
    (
        "rtv-utrecht",
        "RTV Utrecht",
        "RTV Utrecht",
        "https://www.rtvutrecht.nl/rss/nieuws.xml",
        "Utrecht",
        "https://www.rtvutrecht.nl",
        False,
        FEED,
    ),
    (
        "nu",
        "NU.nl",
        "NU.nl",
        "https://www.nu.nl/rss/Algemeen",
        "",
        "https://www.nu.nl",
        False,
        FEED,
    ),
    (
        "ai-report",
        "AI Report",
        "AI Report",
        "https://rss.beehiiv.com/feeds/C9s0hmjoc8.xml",
        "AI",
        "https://www.aireport.nl",
        False,
        FEED,
    ),
    (
        "tech-policy-press",
        "Tech Policy Press",
        "Tech Policy Press",
        "https://techpolicy.press/rss/feed.xml",
        "Internationaal technologiebeleid",
        "https://www.techpolicy.press",
        False,
        FEED,
    ),
]

BY_KEY = {
    key: {
        "key": key,
        "publisher": publisher,
        "name": name,
        "feed_url": feed_url,
        "section": section,
        "site_url": site,
        "subscribed": subscribed,
        "kind": kind,
    }
    for key, publisher, name, feed_url, section, site, subscribed, kind in CATALOG
}
BY_KEY["tech-policy-press"]["language"] = "en"


def host_of(url):
    try:
        return (urlsplit(url or "").hostname or "").removeprefix("www.")
    except ValueError:
        return ""


_BY_NAME = {name.casefold(): publisher for _, publisher, name, *_ in CATALOG}
_BY_HOST = {host_of(site): publisher for _, publisher, _, _, _, site, *_ in CATALOG}
_BY_HOST["teletekst-data.nos.nl"] = "NOS"
_DISPLAY_NAME = {"FD": "Het Financieele Dagblad", "Financial Times": "FT"}


def publisher_name(name, catalog_key=None, *, url=None):
    """One publisher for catalog feeds and articles published on its site."""
    item = BY_KEY.get(catalog_key)
    publisher = item["publisher"] if item else (
        _BY_HOST.get(host_of(url)) or _BY_NAME.get(name.casefold(), name)
    )
    return _DISPLAY_NAME.get(publisher, publisher)


def listing():
    return list(BY_KEY.values())
