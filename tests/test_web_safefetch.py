"""Guarded fetching: screen on every hop, connection guard, capped read, browser gate. No outside network."""
import gzip
import http.server
import json
import socket
import threading

import pytest
import requests

from geoextract.web import safefetch, urlscreen

NAME = "good.example.de"


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        port = self.server.server_address[1]
        if self.path == "/to-attack":
            self.send_response(302)
            self.send_header("Location", f"http://{NAME}:{port}/x?file=../../../etc/passwd")
            self.end_headers()
        elif self.path == "/to-ip":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{port}/page")
            self.end_headers()
        elif self.path == "/loop":
            self.send_response(302)
            self.send_header("Location", "/loop")
            self.end_headers()
        elif self.path == "/bomb":
            body = gzip.compress(b"\0" * 30_000_000)
            self.send_response(200)
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.server.seen.append(self.path)
            body = b"<html>hello</html>"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


@pytest.fixture
def site(tmp_path, monkeypatch):
    """A local web server reachable as http://good.example.de:<port>/ — the guard is told that loopback is public."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.seen = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda host, *a, **k: real("127.0.0.1", *a, **k) if host == NAME else real(host, *a, **k))
    monkeypatch.setattr(urlscreen, "ALLOWED_PORTS", (None, 80, 443, port))
    safefetch.configure(tmp_path)
    yield server, f"http://{NAME}:{port}"
    server.shutdown()
    server.server_close()
    safefetch.configure(None)


def _log(tmp_path):
    p = urlscreen.log_path(tmp_path)
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def test_public_name_that_resolves_to_this_machine_is_not_connected(site, tmp_path):
    server, base = site
    with pytest.raises(requests.RequestException):
        safefetch.session("test").get(base + "/page", timeout=5)
    assert server.seen == []                                  # nothing reached the server
    log = _log(tmp_path)
    assert log[-1]["rule"] == "internal_address"
    assert log[-1]["severity"] == "attack"
    assert "127.0.0.1" in log[-1]["detail"]


def test_hostile_address_is_refused_before_any_request(site, tmp_path, monkeypatch):
    server, base = site
    monkeypatch.setattr(urlscreen, "is_public_ip", lambda ip: True)
    with pytest.raises(safefetch.Refused) as err:
        safefetch.session("imprint").get(base + "/x?T=%2Fproc%2Fself%2Fenviron", timeout=5)
    assert err.value.verdict.rule == "sensitive_file"
    assert server.seen == []
    assert _log(tmp_path)[-1]["stage"] == "imprint"


def test_redirect_hops_are_screened(site, tmp_path, monkeypatch):
    server, base = site
    monkeypatch.setattr(urlscreen, "is_public_ip", lambda ip: True)
    s = safefetch.session("test")
    assert s.get(base + "/page", timeout=5).text == "<html>hello</html>"      # the ordinary case works
    with pytest.raises(safefetch.Refused) as err:
        s.get(base + "/to-attack", timeout=5)
    assert err.value.verdict.rule == "traversal"
    with pytest.raises(safefetch.Refused) as err:
        s.get(base + "/to-ip", timeout=5)
    assert err.value.verdict.rule == "ip_literal"
    assert server.seen == ["/page"]                           # neither forward target was requested
    assert [x["rule"] for x in _log(tmp_path)] == ["traversal", "ip_literal"]
    assert _log(tmp_path)[0]["hop"].endswith("/to-attack")
    with pytest.raises(requests.TooManyRedirects):
        s.get(base + "/loop", timeout=5)


def test_compression_bomb_is_cut(site, monkeypatch):
    _, base = site
    monkeypatch.setattr(urlscreen, "is_public_ip", lambda ip: True)
    r = safefetch.session("test").get(base + "/bomb", timeout=5, stream=True)
    raw = safefetch.read_capped(r, 200_000)
    assert 200_000 <= len(raw) <= 200_000 + 16_384


def test_environment_is_not_trusted():
    s = safefetch.session("test")
    assert s.trust_env is False
    assert s.max_redirects == safefetch.MAX_REDIRECTS


def _ask(port: int, request: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
        c.sendall(request)
        return c.recv(4096)


def test_browser_gate_refuses_internal_targets(site, tmp_path):
    server, base = site
    gate = safefetch.BrowserGate()
    try:
        assert b"403" in _ask(gate.port, b"CONNECT localhost:443 HTTP/1.1\r\nHost: localhost:443\r\n\r\n")
        assert b"403" in _ask(gate.port, b"CONNECT 127.0.0.1:443 HTTP/1.1\r\nHost: 127.0.0.1:443\r\n\r\n")
        assert b"403" in _ask(gate.port, b"CONNECT example.de:22 HTTP/1.1\r\nHost: example.de:22\r\n\r\n")
        # a public-looking name that resolves to this machine: refused by the connection guard
        assert b"403" in _ask(gate.port, f"GET {base}/page HTTP/1.1\r\nHost: {NAME}\r\n\r\n".encode())
        assert b"403" in _ask(gate.port, b"GET http://example.de/?f=../../etc/passwd HTTP/1.1\r\nHost: example.de\r\n\r\n")
        assert server.seen == []
        rules = [x["rule"] for x in _log(tmp_path)]
        assert rules == ["internal_host", "ip_literal", "odd_port", "internal_address", "traversal"]
        assert any(f.startswith("--proxy-server=http://127.0.0.1:") for f in gate.flags())
        assert "--proxy-bypass-list=<-loopback>" in gate.flags()
        assert not any("no-sandbox" in f for f in gate.flags())
    finally:
        gate.close()


def test_browser_gate_passes_an_allowed_page(site, monkeypatch):
    server, base = site
    monkeypatch.setattr(urlscreen, "is_public_ip", lambda ip: True)
    gate = safefetch.BrowserGate()
    try:
        answer = _ask(gate.port, f"GET {base}/page HTTP/1.1\r\nHost: {NAME}\r\n\r\n".encode())
        assert b"200" in answer.split(b"\r\n")[0]
        assert server.seen == ["/page"]
    finally:
        gate.close()


def test_gate_waits_out_an_unreachable_answer(monkeypatch):
    """ENETUNREACH / EHOSTUNREACH is our own line after a burst: wait, try again; any other error is the site's."""
    calls = []

    def fake(host, port, timeout):
        calls.append(host)
        if len(calls) < 3:
            raise OSError(113, "No route to host")
        return "socket"

    monkeypatch.setattr(safefetch, "guarded_connect", fake)
    monkeypatch.setattr(safefetch, "GATE_HOLD_S", 0.01)
    monkeypatch.setattr(safefetch, "GATE_ERRORS", {})
    assert safefetch._gate_connect("example.de", 443) == "socket"
    assert len(calls) == 3 and safefetch.GATE_ERRORS == {"waited (unreachable)": 2}

    def refused(host, port, timeout):
        calls.append(host)
        raise ConnectionRefusedError(111, "refused")

    calls.clear()
    monkeypatch.setattr(safefetch, "guarded_connect", refused)
    try:
        safefetch._gate_connect("example.de", 443)
    except ConnectionRefusedError:
        pass
    assert len(calls) == 1
