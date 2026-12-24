"""Fetch a public web page without letting the URL reach private networks.

The host is resolved once, every address is checked, and the connection is made to
that checked address. Redirects go through the same checks.
"""
import ipaddress
import socket
import time
from email.message import Message
from urllib.parse import urljoin, urlsplit

import certifi
import urllib3

MAX_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 5
MAX_SECONDS = 20
TIMEOUT = urllib3.Timeout(connect=5, read=10)
ALLOWED_PORTS = {"http": 80, "https": 443}
ALLOWED_TYPES = ("text/html", "application/xhtml+xml", "text/plain")
NAT64 = ipaddress.ip_network("64:ff9b::/96")


class FetchError(ValueError):
    """The page cannot be fetched. The message is safe to show to the user."""


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 6:
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip in NAT64 or ip.sixtofour or ip.teredo:
            return False
    return ip.is_global and not ip.is_multicast


def _resolve(host: str, port: int) -> str:
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise FetchError("That website address could not be found.")
    addresses = [item[4][0] for item in found]
    if not addresses or not all(is_public(a) for a in addresses):
        raise FetchError("That address is not a public website.")
    return addresses[0]


def _open(url: str):
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise FetchError("That is not a valid website address.")
    if parts.scheme not in ALLOWED_PORTS or not host:
        raise FetchError("Enter a full address starting with http:// or https://.")
    default_port = ALLOWED_PORTS[parts.scheme]
    if parts.username or parts.password or port not in (None, default_port):
        raise FetchError("That type of address is not supported.")

    try:
        host = host.encode("idna").decode() if not host.isascii() else host
    except UnicodeError:
        raise FetchError("That is not a valid website address.")
    address = _resolve(host, default_port)
    options = {"timeout": TIMEOUT, "retries": False, "maxsize": 1}
    if parts.scheme == "https":
        pool = urllib3.HTTPSConnectionPool(
            address, default_port, server_hostname=host, assert_hostname=host,
            cert_reqs="CERT_REQUIRED", ca_certs=certifi.where(), **options)
    else:
        pool = urllib3.HTTPConnectionPool(address, default_port, **options)

    target = urllib3.util.parse_url(url).request_uri
    response = pool.request(
        "GET", target, redirect=False, preload_content=False,
        headers={
            "Host": f"[{host}]" if ":" in host else host,
            "User-Agent": "Mozilla/5.0 (compatible; WebSummarizer/1.0)",
            "Accept": "text/html,text/plain;q=0.9",
            "Accept-Encoding": "gzip, deflate",
        })
    return pool, response


def fetch_page(url: str) -> tuple[bytes, str | None]:
    """Return the page body and the character set named by the server, if any."""
    deadline = time.monotonic() + MAX_SECONDS
    url = url.strip()
    for _ in range(MAX_REDIRECTS + 1):
        pool = None
        try:
            pool, response = _open(url)
            if response.status in (301, 302, 303, 307, 308) and response.headers.get("Location"):
                url = urljoin(url, response.headers["Location"])
                continue
            if response.status >= 400:
                raise FetchError(f"The website returned an error ({response.status}).")
            content_type = Message()
            content_type["Content-Type"] = response.headers.get("Content-Type", "text/html")
            kind = content_type.get_content_type()
            if kind not in ALLOWED_TYPES:
                raise FetchError("That link is not a web page.")
            body = bytearray()
            for chunk in response.stream(65536, decode_content=True):
                body += chunk
                if len(body) >= MAX_BYTES:
                    break
                if time.monotonic() > deadline:
                    raise FetchError("The website took too long to respond.")
            return bytes(body[:MAX_BYTES]), content_type.get_content_charset()
        except urllib3.exceptions.HTTPError:
            raise FetchError("The website could not be reached.")
        finally:
            if pool is not None:
                response.close()
                pool.close()
    raise FetchError("The website redirected too many times.")
