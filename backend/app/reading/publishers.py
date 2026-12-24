"""Adapters per publisher: how to log in, whether a session is still valid and whether a page
is the full article or only the teaser in front of the paywall.

Lezen logs in with the owner's own subscription, as the owner's browser would: one plain
form login per publisher through ``net.Session`` (public addresses only, a few seconds
between requests per site). Captchas, two-step verification and bot protection are never
bypassed: the adapter stops with ``challenge`` or ``blocked`` and the article keeps its intro
and link. Credentials are only ever posted to the publisher's own login sites.

What works (checked 23-11-2026 without an account; see docs/LEZEN.md):

- NOS, NU.nl, AT5, RTV Utrecht: free, the article page is read directly. NU.nl (DPG) first
  sends visitors to the DPG privacy page; Lezen follows the page's own forward link.
- Follow the Money: a plain login form (``/inloggen``); the page marks logged-in members.
- FD: Keycloak login in two steps (e-mail, then password) at login.fdmg.nl.
- DPG (de Volkskrant, AD): the DPG login refuses non-browser logins ("Inlogpoging
  geblokkeerd"); free articles still work, paid ones fall back to intro and link.
- Financial Times: hCaptcha on the login and a bot check on article pages: ``challenge``.
"""

import json
import re
from dataclasses import dataclass
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup

from app.reading import net
from app.reading.extract import extract

MIN_FREE_WORDS = 40
MIN_PARTIAL_FREE_WORDS = 200
CAPTCHA = re.compile(
    r"g-recaptcha|h-captcha|hcaptcha\.com|recaptcha/api|cf-turnstile|challenges\.cloudflare|"
    r"captcha-delivery|px-captcha|frc-captcha|friendly-challenge|arkoselabs",
    re.I,
)
TWO_STEP = re.compile(
    r"""name=["']?(otp|totp|one-time-code|verification_?code|mfa_?code|two_?factor\w*|"""
    r"""sms_?code|auth_?code)["'\s>]|autocomplete=["']one-time-code""",
    re.I,
)
BOT_WALL = re.compile(
    r"Inlogpoging geblokkeerd|bot-manager|Security Verification|Access Denied|"
    r"Attention Required|Just a moment\.\.\.|Pardon Our Interruption|Request unsuccessful",
    re.I,
)
LOGIN_ERROR = re.compile(
    r"kc-feedback-text|input-error|alert-error|alert-danger|form-error|error-message|"
    r"onjuist|verkeerd(e)?\s+(wachtwoord|e-?mailadres)|login_wrong|ongeldig|klopt niet|"
    r"niet herkend|incorrect|invalid (e-?mail|password|credentials)",
    re.I,
)
EMAIL_NAMES = re.compile(r"e-?mail|user|login|account", re.I)
GATE_HOST = "myprivacy.dpgmedia.nl"


class LoginError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass
class Form:
    action: str
    method: str
    fields: dict
    email_field: str | None
    password_field: str | None
    html: str


def page_class(html, tag):
    match = re.search(rf"<{tag}\b[^>]*\bclass=[\"']([^\"']*)[\"']", html[:200_000], re.I)
    return set((match.group(1) if match else "").split())


def find_forms(html, base):
    soup = BeautifulSoup(html[:1_000_000], "html.parser")
    result = []
    for form in soup.find_all("form"):
        fields, email_field, password_field = {}, None, None
        for field in form.find_all("input"):
            name = field.get("name")
            if not name:
                continue
            kind = (field.get("type") or "text").lower()
            if kind == "password":
                password_field = password_field or name
            elif kind == "email" or (
                kind == "text" and EMAIL_NAMES.search(name) and email_field is None
            ):
                email_field = email_field or name
            elif kind == "checkbox":
                if "remember" in name.lower() or field.has_attr("checked"):
                    fields[name] = field.get("value") or "on"
            elif kind in {"hidden", "text"}:
                fields[name] = field.get("value") or ""
        result.append(
            Form(
                action=urljoin(base, form.get("action") or base),
                method=(form.get("method") or "get").lower(),
                fields=fields,
                email_field=email_field,
                password_field=password_field,
                html=str(form)[:200_000],
            )
        )
    return result


def auto_post(form):
    """An OpenID 'form_post' page: only hidden fields (code, state), submitted by script."""
    return (
        form.method == "post"
        and not form.email_field
        and not form.password_field
        and bool(form.fields)
        and any(k in form.fields for k in ("code", "state", "id_token", "SAMLResponse"))
    )


def walled(response):
    head = response.text[:10_000]
    if response.status == 200:
        title = re.search(r"<title[^>]*>([^<]{1,200})", head, re.I)
        return bool(title and BOT_WALL.search(title[1]))
    return response.status in {403, 406, 429, 503} and bool(BOT_WALL.search(head))


class Publisher:
    key = "generic"
    name = "Overige bron"
    short = "deze bron"
    sites: tuple = ()
    paid = False
    catalog: tuple = ()
    selectors: tuple = ()
    login_sites: tuple = ()
    login_url = ""
    check_url = ""
    note = ""
    # The newspaper blocks automatic logins: paid articles open in its own app or browser.
    browser_only = False

    # ----- article pages -----

    def open(self, session, url):
        """The article page, past a DPG privacy page when that comes first."""
        if self.paid:
            url = urlsplit(url)._replace(scheme="https").geturl()
        allowed = self.allowed if self.paid else None
        page = session.get(url, allowed=allowed)
        if urlsplit(page.url).hostname == GATE_HOST:
            match = re.search(r"decodeURIComponent\('([^']{10,2000})'\)", page.text)
            target = unquote(match.group(1)) if match else ""
            if not target or net.site_of(urlsplit(target).hostname) != net.site_of(
                urlsplit(url).hostname
            ):
                raise net.FetchError("consent")
            page = session.get(target, referer=page.url, allowed=allowed)
        return page

    def logged_in(self, page):
        """True, False or None (cannot tell) for a page fetched with the session."""
        return None

    def has_access(self, page):
        return True

    def read(self, page):
        return extract(page.text, page.url, self.selectors)

    def judge(self, page, found, logged_in=None):
        """'full', 'teaser', 'login', 'blocked' or 'failed' for a fetched page."""
        if walled(page):
            return "blocked"
        if page.status in {404, 410}:
            return "missing"
        if page.status == 429:
            return "limited"
        if page.status in {401, 403}:
            return "login" if self.paid else "blocked"
        if page.status != 200:
            return "failed"
        if not self.paid:
            if found.free is False:
                return "teaser"
            return "full" if found.words >= MIN_FREE_WORDS else "failed"
        if found.free is True and found.words >= MIN_FREE_WORDS:
            return "full"
        state = self.logged_in(page) if logged_in is None else logged_in
        if state is False:
            return "login"
        if not self.has_access(page):
            return "teaser"
        if state is not True:
            return "teaser"
        return "full" if found.words >= MIN_FREE_WORDS else "teaser"

    # ----- login -----

    def allowed(self, url):
        parts = urlsplit(url)
        return parts.scheme == "https" and parts.hostname in self.login_sites

    def login(self, session, email, password):
        """Log in with a plain form; LoginError(code) when that is not possible."""
        if not self.login_url:
            raise LoginError("unsupported")
        page = session.get(self.login_url, allowed=self.allowed)
        page = self.form_login(session, page, email, password)
        self.verify(session, page)

    def form_login(self, session, page, email, password, steps=4):
        sent_password = False
        for _ in range(steps):
            if CAPTCHA.search(page.text[:200_000]) or TWO_STEP.search(page.text[:200_000]):
                raise LoginError("challenge")
            if walled(page):
                raise LoginError("blocked")
            forms = find_forms(page.text, page.url)
            hidden = next((f for f in forms if auto_post(f)), None)
            if hidden is not None:
                if not self.allowed(hidden.action):
                    raise LoginError("changed")
                page = session.post(
                    hidden.action, data=hidden.fields, referer=page.url, allowed=self.allowed
                )
                continue
            form = next((f for f in forms if f.password_field or f.email_field), None)
            if form is None:
                if sent_password or self.logged_in(page) is True:
                    return page
                raise LoginError("challenge" if CAPTCHA.search(page.text) else "changed")
            if sent_password and form.password_field:
                if LOGIN_ERROR.search(form.html) or LOGIN_ERROR.search(page.text[:200_000]):
                    raise LoginError("credentials")
                raise LoginError("changed")
            if form.method != "post" or not self.allowed(form.action):
                raise LoginError("changed")
            data = dict(form.fields)
            if form.email_field:
                data[form.email_field] = email
            if form.password_field:
                data[form.password_field] = password
                sent_password = True
            page = session.post(form.action, data=data, referer=page.url, allowed=self.allowed)
        if walled(page):
            raise LoginError("blocked")
        forms = find_forms(page.text, page.url)
        if any(TWO_STEP.search(f.html) for f in forms) or CAPTCHA.search(page.text[:200_000]):
            raise LoginError("challenge")
        if any(f.password_field for f in forms):
            raise LoginError("credentials" if LOGIN_ERROR.search(page.text) else "changed")
        return page

    def verify(self, session, page, check_url=None):
        """After the form: check on a page of the site that the session is logged in."""
        url = check_url or self.check_url
        if url:
            page = session.get(url, allowed=self.allowed)
        if CAPTCHA.search(page.text[:200_000]) or TWO_STEP.search(page.text[:200_000]):
            raise LoginError("challenge")
        if walled(page):
            raise LoginError("blocked")
        state = self.logged_in(page)
        if state is False:
            raise LoginError("credentials")
        if state is None:
            raise LoginError("changed")
        if not self.has_access(page):
            raise LoginError("subscription")


class Free(Publisher):
    def __init__(self, key, name, sites, catalog, selectors=(), note=""):
        self.key, self.name, self.short = key, name, name
        self.sites, self.catalog, self.selectors, self.note = sites, catalog, selectors, note


class AiReport(Free):
    def __init__(self):
        super().__init__("aireport", "AI Report", ("aireport.nl", "ai-report.beehiiv.com"),
                         ("ai-report",), ("#content-blocks",))

    def read(self, page):
        found = super().read(page)
        cleaned = []
        for block in found.blocks:
            text = block.get("text", "") if isinstance(block, dict) else ""
            if re.match(r"^(Al geabonneerd\? Inloggen|Dit zit achter de betaalmuur)", text, re.I):
                # Only the public part: say so at the end, so the reader shows a note and
                # leaving the article does not mark it as read.
                cleaned.append({"type": "paywall", "text": ""})
                break
            cleaned.append(block)
        found.blocks = cleaned
        found.words = 0
        for block in cleaned:
            if isinstance(block, dict):
                text = (
                    " ".join(block.get("items", []))
                    if block.get("type") == "list"
                    else block.get("text", "")
                )
                found.words += len(text.split())
        return found

    def judge(self, page, found, logged_in=None):
        if walled(page):
            return "blocked"
        if page.status in {404, 410}:
            return "missing"
        if page.status == 429:
            return "limited"
        if page.status in {401, 403}:
            return "blocked"
        if page.status != 200:
            return "failed"
        if found.words >= MIN_PARTIAL_FREE_WORDS:
            return "full"
        if found.free is False:
            return "teaser"
        return "full" if found.words >= MIN_FREE_WORDS else "failed"


class Dpg(Publisher):
    key = "dpg"
    name = "DPG Media (de Volkskrant en AD)"
    short = "DPG Media"
    sites = ("volkskrant.nl", "ad.nl")
    paid = True
    catalog = (
        "volkskrant",
        "volkskrant-achtergrond",
        "volkskrant-opinie",
        "volkskrant-economie",
        "ad",
    )
    selectors = ("#article-content",)
    login_sites = (
        "volkskrant.nl",
        "www.volkskrant.nl",
        "login2.volkskrant.nl",
        "ad.nl",
        "www.ad.nl",
        "login2.ad.nl",
        "login.dpgmedia.nl",
        "account.dpgmedia.nl",
        "myaccount.dpgmedia.nl",
        GATE_HOST,
    )
    login_url = "https://www.volkskrant.nl/login?redirectUri=/"
    check_url = "https://www.volkskrant.nl/"
    browser_only = True
    note = (
        "DPG Media blokkeert automatisch inloggen. Gratis artikelen lees je wel in Lezen; "
        "betaalde artikelen openen in de app of browser van de krant."
    )

    def logged_in(self, page):
        text = page.text
        if 'data-button-state="not-logged-in"' in text or '"isLoggedIn":false' in text:
            return False
        if 'data-button-state="logged-in"' in text or '"isLoggedIn":true' in text:
            return True
        return None

    def login(self, session, email, password):
        super().login(session, email, password)
        other = session.get("https://www.ad.nl/login?redirectUri=/", allowed=self.allowed)
        if self.logged_in(other) is not True:
            other = self.form_login(session, other, email, password)
        super().verify(session, other, check_url="https://www.ad.nl/")


class Fd(Publisher):
    key = "fd"
    name = "Het Financieele Dagblad"
    short = "FD"
    sites = ("fd.nl",)
    paid = True
    catalog = ("fd",)
    selectors = ("div.article-content",)
    login_sites = ("fd.nl", "www.fd.nl", "login.fdmg.nl")
    login_url = "https://fd.nl/login"
    check_url = "https://fd.nl/"
    note = "Inloggen in twee stappen (e-mail, dan wachtwoord) bij login.fdmg.nl."

    def logged_in(self, page):
        classes = page_class(page.text, "html")
        if "upsell-login" in classes:
            return False
        if "no-access" in classes or "access" in classes or "has-access" in classes:
            return True
        if re.search(r"/logout|uitloggen", page.text[:400_000], re.I):
            return True
        return None

    def has_access(self, page):
        return "no-access" not in page_class(page.text, "html")


class Ftm(Publisher):
    key = "ftm"
    name = "Follow the Money"
    short = "Follow the Money"
    sites = ("ftm.nl",)
    paid = True
    catalog = ("ftm",)
    selectors = ("article.article div.body",)
    login_sites = ("ftm.nl", "www.ftm.nl")
    login_url = "https://www.ftm.nl/inloggen"
    check_url = "https://www.ftm.nl/"
    note = "Gewoon inlogformulier op ftm.nl; 'Ingelogd blijven' staat aan."

    def classes(self, page):
        """Class names next to the login and membership markers. Membership markers can sit on
        their own element (without logged_in/logged_out), so they are looked for separately."""
        found = set()
        for match in re.finditer(r"class=\"([^\"]*\blogged_(?:in|out)\b[^\"]*)\"", page.text):
            found.update(match.group(1).split())
        for match in re.finditer(r"class=\"[^\"]*\b(not_member|no-member)\b[^\"]*\"", page.text):
            found.add(match.group(1))
        return found

    def user(self, page):
        match = re.search(r"window\.FTM\.user\s*=\s*", page.text[:400_000])
        if not match:
            return None
        try:
            value, _ = json.JSONDecoder().raw_decode(page.text[match.end() :])
        except (ValueError, TypeError):
            return None
        return value if isinstance(value, dict) else None

    def logged_in(self, page):
        user = self.user(page)
        if user is not None and isinstance(user.get("loggedIn"), bool):
            return user["loggedIn"]
        classes = self.classes(page)
        if "logged_out" in classes:
            return False
        if "logged_in" in classes:
            return True
        return None

    def has_access(self, page):
        user = self.user(page)
        if user is not None:
            if isinstance(user.get("isMember"), bool):
                return user["isMember"]
            subscription = user.get("subscription")
            if isinstance(subscription, dict) and isinstance(subscription.get("isPaidType"), bool):
                return subscription["isPaidType"]
        classes = self.classes(page)
        return not ({"not_member", "no-member"} & classes)


class Ft(Publisher):
    key = "ft"
    name = "Financial Times"
    short = "FT"
    sites = ("ft.com",)
    paid = True
    catalog = ("ft",)
    selectors = ("article#article-body", "div.article__content-body", "#article-body")
    login_sites = ("ft.com", "www.ft.com", "accounts.ft.com")
    login_url = "https://accounts.ft.com/login"
    check_url = "https://www.ft.com/myaccount"
    browser_only = True
    note = (
        "De FT blokkeert automatisch inloggen (hCaptcha) en artikelpagina's (botcontrole). "
        "Artikelen openen in de FT-app of browser; Lezen houdt intro en link."
    )

    def logged_in(self, page):
        if "Sign In" in page.text[:300_000] and "Sign Out" not in page.text[:300_000]:
            return False
        if "Sign Out" in page.text[:300_000]:
            return True
        return None


GENERIC = Publisher()
PUBLISHERS = {
    adapter.key: adapter
    for adapter in (
        Dpg(),
        Fd(),
        Ftm(),
        Ft(),
        AiReport(),
        Free(
            "tech-policy-press",
            "Tech Policy Press",
            ("techpolicy.press",),
            ("tech-policy-press",),
        ),
        Free(
            "nos",
            "NOS",
            ("nos.nl",),
            ("nos", "nos-binnenland", "nos-buitenland", "nos-economie", "nos-politiek"),
        ),
        Free(
            "nu",
            "NU.nl",
            ("nu.nl",),
            ("nu",),
            ("article.blocks-container-article div[data-block='TextBlock']",),
            "Gaat langs de privacymelding van DPG zoals de pagina zelf doorstuurt.",
        ),
        Free("at5", "AT5", ("at5.nl",), ("at5",), ("div[class*='article-block_wrapper']",)),
        Free("rtvutrecht", "RTV Utrecht", ("rtvutrecht.nl",), ("rtv-utrecht",)),
    )
}
BY_SITE = {site: adapter for adapter in PUBLISHERS.values() for site in adapter.sites}
LOGIN_PUBLISHERS = [adapter for adapter in PUBLISHERS.values() if adapter.paid]


def for_url(url):
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return GENERIC
    return BY_SITE.get(host.lower().removeprefix("www."), BY_SITE.get(net.site_of(host), GENERIC))
