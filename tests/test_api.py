import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("OPENAI_API_KEY", "not-a-real-key")
import main  # noqa: E402
import rate_limit  # noqa: E402
import safe_fetch  # noqa: E402
from rate_limit import RateLimiter  # noqa: E402
from safe_fetch import FetchError, fetch_page, is_public  # noqa: E402


@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.0.0.5", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0",
    "224.0.0.1", "255.255.255.255", "::1", "::", "fe80::1", "fe80::1%eth0", "fd00::1", "ff02::1",
    "::ffff:127.0.0.1", "::ffff:169.254.169.254", "64:ff9b::a9fe:a9fe", "2002:7f00:1::",
])
def test_private_addresses_are_blocked(address):
    assert not is_public(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "93.184.216.34", "2606:4700::1111", "::ffff:8.8.8.8"])
def test_public_addresses_are_allowed(address):
    assert is_public(address)


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost/", "http://2130706433/", "http://0x7f.1/", "http://[::1]/",
    "http://[::ffff:127.0.0.1]/", "http://169.254.169.254/latest/meta-data/", "https://10.0.0.1/",
    "file:///etc/passwd", "ftp://example.com/", "http://example.com:22/", "http://user:pw@example.com/",
    "http://example.com@127.0.0.1/", "example.com", "http://", "http://[bad", "http://a:99999/", "",
])
def test_unsafe_urls_are_refused(url):
    with pytest.raises(FetchError):
        fetch_page(url)


def test_refused_if_any_address_is_private(monkeypatch):
    monkeypatch.setattr(safe_fetch.socket, "getaddrinfo", lambda *a, **k: [
        (0, 0, 0, "", ("8.8.8.8", 80)), (0, 0, 0, "", ("127.0.0.1", 80))])
    with pytest.raises(FetchError):
        fetch_page("http://mixed.example/")


@pytest.fixture
def site(monkeypatch):
    """A local web server that stands in for the public site http://site.example/."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.headers["Host"], self.path))
            routes = {
                "/": (200, "text/html; charset=latin-1", "<nav>menu</nav><p>Caf\u00e9 news</p>".encode("latin-1"), None),
                "/to-private": (302, "text/html", b"", "http://169.254.169.254/latest/"),
                "/relative": (302, "text/html", b"", "/"),
                "/loop": (302, "text/html", b"", "/loop"),
                "/big": (200, "text/html", b"x" * (3 * 1024 * 1024), None),
                "/zip": (200, "application/zip", b"PK", None),
            }
            status, kind, body, location = routes.get(self.path, (404, "text/html", b"", None))
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            if location:
                self.send_header("Location", location)
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    real_public, real_lookup = safe_fetch.is_public, socket.getaddrinfo

    def lookup(host, port, *a, **k):
        if host == "site.example":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
        return real_lookup(host, port, *a, **k)

    monkeypatch.setattr(safe_fetch.socket, "getaddrinfo", lookup)
    monkeypatch.setattr(safe_fetch, "is_public", lambda a: a == "127.0.0.1" or real_public(a))
    monkeypatch.setitem(safe_fetch.ALLOWED_PORTS, "http", server.server_port)
    yield seen
    server.shutdown()


def test_fetches_a_page(site):
    body, charset = fetch_page("http://site.example/")
    assert "Caf\u00e9" in body.decode(charset) and site == [("site.example", "/")]


def test_redirects(site):
    assert b"news" in fetch_page("http://site.example/relative")[0]
    with pytest.raises(FetchError, match="not a public"):
        fetch_page("http://site.example/to-private")
    with pytest.raises(FetchError, match="too many"):
        fetch_page("http://site.example/loop")


def test_size_type_and_errors(site):
    assert len(fetch_page("http://site.example/big")[0]) == safe_fetch.MAX_BYTES
    for path in ("zip", "missing"):
        with pytest.raises(FetchError):
            fetch_page(f"http://site.example/{path}")


@pytest.fixture
def client(monkeypatch):
    sent = []

    def create(**kwargs):
        sent.append(kwargs["messages"][1]["content"])
        return NS(choices=[NS(message=NS(content="A summary."))])

    monkeypatch.setattr(main, "client", NS(chat=NS(completions=NS(create=create))))
    monkeypatch.setattr(rate_limit, "limiter", RateLimiter(2, 100))
    c = TestClient(main.app)
    c.sent = sent
    return c


def test_summarize(client, site):
    assert client.post("/summarize", json={"url": "http://site.example/"}).json() == {"summary": "A summary."}
    assert "Caf\u00e9 news" in client.sent[0] and "menu" not in client.sent[0]


def test_unsafe_url_then_rate_limit(client):
    for _ in range(2):
        assert client.post("/summarize", json={"url": "http://127.0.0.1/"}).status_code == 400
    assert client.post("/summarize", json={"url": "http://127.0.0.1/"}).status_code == 429
    assert client.sent == []


def test_rate_limits():
    now = [0.0]
    limiter = RateLimiter(2, 3, clock=lambda: now[0])
    limiter.check("a")
    limiter.check("a")
    with pytest.raises(HTTPException):
        limiter.check("a")          # per-client limit
    limiter.check("b")
    now[0] = 61
    with pytest.raises(HTTPException):
        limiter.check("c")          # daily limit
    now[0] = 86401
    limiter.check("a")
