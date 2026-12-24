"""Fetch public feeds and web pages safely: http(s) only, public addresses, small and quick.

Every address (also after a redirect) is checked before Lezen connects: no credentials in the
address, only ports 80/443 and every resolved IP must be a public (global) address. After
validating DNS, Lezen connects to a checked IP and verifies TLS against the original host.
"""

import ipaddress
import logging
import socket
import time
import zlib
from dataclasses import dataclass
from http.cookiejar import Cookie
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

logging.getLogger("httpx").setLevel(logging.WARNING)
MAX_BYTES = 3_000_000
TIMEOUT = httpx.Timeout(10, connect=5)
REDIRECTS = 4
# A whole download, redirects and slow sending included, never takes longer than this; the time
# limit above is per network step only.
DOWNLOAD_SECONDS = 30
PAGE_SECONDS = 45
MAX_ADDRESSES = 3  # checked addresses tried one after another when connecting fails
AGENT = "Mozilla/5.0 (compatible; Lezen/1.0; persoonlijke feedlezer)"
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".arpa")


class FetchError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


# Only these encodings are asked for and accepted, and they are unpacked here in steps, so a
# small compressed answer can never grow past the byte limit in memory (a "zip bomb").
ACCEPT_ENCODING = "gzip, deflate"


def _inflater(encoding):
    if encoding in {"gzip", "x-gzip"}:
        return zlib.decompressobj(16 + zlib.MAX_WBITS)
    if encoding == "deflate":
        return None  # zlib-wrapped or raw: decided on the first bytes
    raise FetchError("unavailable")


def past(deadline):
    if deadline is not None and time.monotonic() > deadline:
        raise FetchError("timeout")


def read_limited(response, limit, deadline=None):
    """The body of a streamed response, unpacked, never more than ``limit`` bytes in memory and
    never past ``deadline`` (a server that sends one byte at a time cannot hold a round up)."""
    encoding = response.headers.get("Content-Encoding", "").strip().lower()
    chunks, size = [], 0

    def keep(data):
        nonlocal size
        past(deadline)
        size += len(data)
        if size > limit:
            raise FetchError("large")
        chunks.append(data)

    # A response built in memory (httpx.MockTransport in tests) was already read and unpacked
    # by httpx; a real network answer is always streamed and unpacked here.
    if response.is_stream_consumed and hasattr(response, "_content"):
        keep(response._content)
        return b"".join(chunks)
    raw_chunks = response.iter_raw()
    if encoding in {"", "identity"}:
        for chunk in raw_chunks:
            keep(chunk)
        return b"".join(chunks)
    inflater = _inflater(encoding)
    gzip = encoding in {"gzip", "x-gzip"}
    prefix = b""
    for chunk in raw_chunks:
        past(deadline)
        if inflater is None:  # deflate: zlib header (78 xx) or a raw stream
            chunk = prefix + chunk
            if len(chunk) < 2:
                prefix = chunk
                continue
            wrapped = chunk[0] & 0x0F == 8 and (chunk[0] << 8 | chunk[1]) % 31 == 0
            inflater = zlib.decompressobj(zlib.MAX_WBITS if wrapped else -zlib.MAX_WBITS)
        data = chunk
        while data:
            if inflater.eof:
                if not gzip:
                    raise FetchError("unavailable")
                inflater = _inflater(encoding)
            try:
                out = inflater.decompress(data, limit - size + 1)
            except zlib.error:
                raise FetchError("unavailable") from None
            keep(out)
            data = inflater.unused_data if inflater.eof else inflater.unconsumed_tail
    if inflater is None or not inflater.eof:
        raise FetchError("unavailable")
    return b"".join(chunks)


@dataclass
class Page:
    url: str
    body: bytes | None  # None: not modified (304)
    content_type: str
    etag: str | None
    last_modified: str | None


def public_ip(value) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def check_url(value) -> str:
    """The cleaned address, or FetchError("address"/"private") for anything not public."""
    if not isinstance(value, str):
        raise FetchError("address")
    value = value.strip()
    if not value or len(value) > 2048 or any(ord(c) < 33 or ord(c) == 127 for c in value):
        raise FetchError("address")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise FetchError("address") from None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").rstrip(".").lower()
    if scheme not in {"http", "https"} or not host or parts.username is not None:
        raise FetchError("address")
    if port not in {None, 80, 443}:
        raise FetchError("address")
    try:
        ipaddress.ip_address(host)
        literal = True
    except ValueError:
        literal = False
    if literal:
        if not public_ip(host):
            raise FetchError("private")
    elif host == "localhost" or host.endswith(BLOCKED_SUFFIXES) or "." not in host:
        raise FetchError("private")
    return urlunsplit((scheme, parts.netloc, parts.path or "/", parts.query, ""))


def resolve(host, port):
    """All addresses for a host name (separate so tests can replace it)."""
    try:
        return {info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        raise FetchError("unavailable") from None


def check_addresses(url):
    """Every address of the host, all checked as public; IPv4 first, in a fixed order."""
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    addresses = resolve(parts.hostname, port)
    if not addresses or not all(public_ip(a) for a in addresses):
        raise FetchError("private")
    return sorted(addresses, key=lambda address: (ipaddress.ip_address(address).version, address))


def check_host(url):
    return check_addresses(url)[0]


def pinned(url):
    """Request extensions that pin the connection to the checked addresses of ``url``."""
    addresses = check_addresses(url)
    return {"lezen_public_ip": addresses[0], "lezen_public_ips": addresses[:MAX_ADDRESSES]}


class PublicTransport(httpx.HTTPTransport):
    """Pin each connection to a validated IP, preserving Host and TLS SNI."""

    def __init__(self):
        # A single IP can serve multiple hostnames with different certificates.
        super().__init__(trust_env=False, limits=httpx.Limits(max_keepalive_connections=0))

    def handle_request(self, request):
        # A host with several checked addresses: when one cannot be reached, try the next. Only a
        # failed connection is retried, never a request that reached the server.
        addresses = request.extensions.get("lezen_public_ips") or [
            request.extensions["lezen_public_ip"]
        ]
        failure = None
        for address in addresses:
            attempt = httpx.Request(
                request.method,
                request.url.copy_with(host=address),
                headers=request.headers,
                stream=request.stream,
                extensions={**request.extensions, "sni_hostname": request.url.host},
            )
            try:
                return super().handle_request(attempt)
            except httpx.ConnectError as exc:
                failure = exc
        raise failure


def peer_is_public(response) -> bool:
    stream = response.extensions.get("network_stream")
    if stream is None:
        return True  # transports without a socket (tests); the name was checked before
    try:
        address = stream.get_extra_info("server_addr")
    except Exception:  # noqa: BLE001  (unknown stream type: rely on the earlier check)
        return True
    if not address:
        return True
    return public_ip(address[0])


def client():
    return httpx.Client(
        timeout=TIMEOUT, follow_redirects=False, trust_env=False, transport=PublicTransport()
    )


def download(
    url, *, etag=None, modified=None, accept="*/*", limit=MAX_BYTES, https_only=False,
    seconds=DOWNLOAD_SECONDS,
):
    deadline = time.monotonic() + seconds
    url = check_url(url)
    headers = {"Accept": accept, "User-Agent": AGENT, "Accept-Encoding": ACCEPT_ENCODING}
    if etag:
        headers["If-None-Match"] = etag
    if modified:
        headers["If-Modified-Since"] = modified
    try:
        with client() as http:
            for _ in range(REDIRECTS + 1):
                if https_only and urlsplit(url).scheme != "https":
                    raise FetchError("denied")
                past(deadline)
                with http.stream("GET", url, headers=headers, extensions=pinned(url)) as response:
                    if not peer_is_public(response):
                        raise FetchError("private")
                    status = response.status_code
                    if status in {301, 302, 303, 307, 308}:
                        target = urljoin(url, response.headers.get("Location", ""))
                        url = check_url(target)
                        # Conditional tokens belong to the old address.
                        headers = {
                            "Accept": accept, "User-Agent": AGENT,
                            "Accept-Encoding": ACCEPT_ENCODING,
                        }
                        continue
                    if status == 304:
                        return Page(url, None, "", etag, modified)
                    if status in {401, 403}:
                        raise FetchError("denied")
                    if status in {404, 410}:
                        raise FetchError("missing")
                    if status == 429:
                        raise FetchError("limited")
                    if status != 200:
                        raise FetchError("unavailable")
                    declared = response.headers.get("Content-Length")
                    if declared and declared.isdigit() and int(declared) > limit:
                        raise FetchError("large")
                    return Page(
                        url,
                        read_limited(response, limit, deadline),
                        response.headers.get("Content-Type", "")[:200].lower(),
                        response.headers.get("ETag", "")[:500] or None,
                        response.headers.get("Last-Modified", "")[:500] or None,
                    )
    except FetchError:
        raise
    except httpx.TimeoutException:
        raise FetchError("timeout") from None
    except (httpx.HTTPError, ValueError, UnicodeError):
        raise FetchError("unavailable") from None
    raise FetchError("redirects")


# ---------- Article pages with a session (full text) ----------

PAGE_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
PAGE_BYTES = 4_000_000
SESSION_REDIRECTS = 8
PACE_SECONDS = 3.0
MAX_COOKIES = 120


def site_of(host):
    """'www.volkskrant.nl' and 'login2.volkskrant.nl' share 'volkskrant.nl'."""
    labels = (host or "").rstrip(".").lower().split(".")
    return ".".join(labels[-2:]) if len(labels) >= 2 else (host or "")


class Pacer:
    """At most one request per few seconds per site, across threads of this process."""

    def __init__(self, interval=PACE_SECONDS, clock=None, sleep=None):
        import threading
        import time

        self.interval = interval
        self.clock = clock or time.monotonic
        self.sleep = sleep or time.sleep
        self.next = {}
        self.lock = threading.Lock()

    def wait(self, host):
        site = site_of(host)
        with self.lock:
            now = self.clock()
            start = max(now, self.next.get(site, 0.0))
            self.next[site] = start + self.interval
        if start > now:
            self.sleep(start - now)


PACER = Pacer()


@dataclass
class Response:
    url: str
    status: int
    text: str
    headers: dict
    history: list


class Session:
    """A cookie session for one publisher. Every hop is checked like ``download``.

    Cookies come in and go out as plain dicts so they can be sealed; they are never logged.
    The pacer is applied to every request, including redirects.
    """

    transport = None  # tests replace the network with an httpx.MockTransport

    def __init__(self, cookies=None, pacer=None):
        self.pacer = pacer or PACER
        self.http = httpx.Client(
            timeout=TIMEOUT,
            follow_redirects=False,
            trust_env=False,
            transport=self.transport or PublicTransport(),
        )
        for item in cookies or []:
            try:
                domain = item["domain"]
                if not domain:
                    continue
                self.http.cookies.jar.set_cookie(
                    Cookie(
                        version=0,
                        name=item["name"],
                        value=item["value"],
                        port=None,
                        port_specified=False,
                        domain=domain,
                        domain_specified=item.get("domain_specified", False),
                        domain_initial_dot=domain.startswith("."),
                        path=item["path"],
                        path_specified=True,
                        secure=item.get("secure", True),
                        expires=item.get("expires"),
                        discard=item.get("expires") is None,
                        comment=None,
                        comment_url=None,
                        rest={},
                    )
                )
            except (KeyError, TypeError):
                continue

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self.http.close()

    def cookies(self):
        self.http.cookies.jar.clear_expired_cookies()
        result = []
        for cookie in list(self.http.cookies.jar)[:MAX_COOKIES]:
            if cookie.value is None:
                continue
            result.append(
                {
                    "name": cookie.name[:200],
                    "value": cookie.value[:4096],
                    "domain": (cookie.domain or "")[:253],
                    "path": (cookie.path or "/")[:200],
                    "domain_specified": cookie.domain_specified,
                    "secure": cookie.secure,
                    "expires": cookie.expires,
                }
            )
        return result

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url, data=None, **kwargs):
        return self.request("POST", url, data=data, **kwargs)

    def request(
        self, method, url, *, data=None, headers=None, referer=None, limit=PAGE_BYTES, allowed=None,
        seconds=PAGE_SECONDS,
    ):
        deadline = time.monotonic() + seconds
        url = check_url(url)
        history = []
        base = {
            "User-Agent": AGENT,
            "Accept": PAGE_ACCEPT,
            "Accept-Language": "nl-NL,nl;q=0.9,en;q=0.8",
            "Accept-Encoding": ACCEPT_ENCODING,
        }
        if referer:
            parts = urlsplit(referer)
            base["Referer"] = urlunsplit((parts.scheme, parts.netloc, "/", "", ""))
        base.update(headers or {})
        try:
            for _ in range(SESSION_REDIRECTS + 1):
                if allowed is not None and not allowed(url):
                    raise FetchError("denied")
                self.pacer.wait(urlsplit(url).hostname)
                past(deadline)
                with self.http.stream(
                    method, url, data=data, headers=base, extensions=pinned(url)
                ) as response:
                    if not peer_is_public(response):
                        raise FetchError("private")
                    status = response.status_code
                    if status in {301, 302, 303, 307, 308}:
                        history.append(url)
                        target = urljoin(url, response.headers.get("Location", ""))
                        target = check_url(target)
                        if (
                            method == "POST"
                            and status in {307, 308}
                            and (
                                httpx.URL(target).netloc != httpx.URL(url).netloc
                                or urlsplit(target).scheme != urlsplit(url).scheme
                            )
                        ):
                            raise FetchError("denied")
                        url = target
                        if status in {301, 302, 303}:
                            method, data = "GET", None
                        base.pop("Content-Type", None)
                        continue
                    declared = response.headers.get("Content-Length")
                    if declared and declared.isdigit() and int(declared) > limit:
                        raise FetchError("large")
                    raw = read_limited(response, limit, deadline)
                    encoding = response.charset_encoding or "utf-8"
                    try:
                        text = raw.decode(encoding, errors="replace")
                    except LookupError:
                        text = raw.decode("utf-8", errors="replace")
                    return Response(
                        url,
                        status,
                        text,
                        {k.lower(): v[:500] for k, v in response.headers.items()},
                        history,
                    )
        except FetchError:
            raise
        except httpx.TimeoutException:
            raise FetchError("timeout") from None
        except (httpx.HTTPError, ValueError, UnicodeError):
            raise FetchError("unavailable") from None
        raise FetchError("redirects")
