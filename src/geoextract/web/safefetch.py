"""Guarded fetching: the only way this package requests an address it did not choose itself.

`session(stage)` returns a `requests` session that
1. screens every address with `urlscreen.check` before it is sent — the first one AND every
   redirect hop (a harmless address may forward to a hostile one);
2. looks at the address the socket really connects to: a public host name may resolve to
   127.0.0.1, to the home router or to a cloud metadata service. Only globally routable
   addresses are connected, and the connection goes to exactly the address that was tested
   (no second name lookup in between);
3. ignores proxy settings and stored credentials of the environment (`trust_env = False`);
4. follows at most `MAX_REDIRECTS` forwards.

A refusal raises `Refused` (a `requests.RequestException`, so existing error handling
treats it like a failed request) and is written to `web/url_screen_log.jsonl`.

`read_capped` reads an answer under a byte limit (counted on the decompressed bytes, so a
compression bomb is cut) and a total time limit (the `timeout` of `requests` only limits
each single socket wait, a slow drip could hold a worker for hours).

`BrowserGate` is the same guard for the headless browser: a small local forward proxy.
The browser sends every connection through it (page, forwards, scripts, frames), so the
guard also holds for requests the page itself triggers.

Trusted, fixed endpoints (the search service, the Internet Archive index, Wikidata) keep
using a plain session: their address is ours, not data.
"""
from __future__ import annotations

import select
import socket
import socketserver
import threading
import time
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import (
    ConnectTimeoutError,
    LocationValueError,
    NameResolutionError,
    NewConnectionError,
)

from . import urlscreen
from .urlscreen import Verdict

__all__ = ["MAX_REDIRECTS", "TOTAL_SECONDS", "BrowserGate", "Refused", "SafeSession", "browser_gate", "configure",
           "guarded_connect", "read_capped", "session"]

MAX_REDIRECTS = 5
TOTAL_SECONDS = 45.0        # whole answer, all chunks
_STATE: dict[str, object] = {"log": None, "configured": False}
_CTX = threading.local()


class Refused(requests.exceptions.InvalidURL):
    """The address was not requested: the screen or the connection guard refused it."""

    def __init__(self, url: str, verdict: Verdict):
        super().__init__(f"refused ({verdict.rule}): {url[:200]}")
        self.url, self.verdict = url, verdict


def configure(data_root: Path | None) -> None:
    """Where refusals are logged. Without a call the default data folder is used."""
    _STATE["log"] = urlscreen.log_path(data_root) if data_root is not None else None
    _STATE["configured"] = True


def _log() -> Path | None:
    if not _STATE["configured"]:
        from .. import paths
        try:
            configure(paths.data_root(None))
        except Exception:                                   # noqa: BLE001 — no data folder: screen still works, no log
            _STATE["configured"] = True
    return _STATE["log"]  # type: ignore[return-value]


def _refuse(url: str, verdict: Verdict, stage: str, **context: object) -> None:
    urlscreen.record(_log(), url, verdict, stage, **context)


def guarded_connect(host: str, port: int, timeout: float | None = 15.0, source_address=None,
                    socket_options=None) -> socket.socket:
    """Resolve ``host``, refuse when ANY answer is not a public address, connect to a tested address."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    inner = sorted({str(i[4][0]) for i in infos if not urlscreen.is_public_ip(str(i[4][0]))})
    if inner or not infos:
        verdict = Verdict(False, "internal_address", ", ".join(inner)[:80] or "no address")
        _refuse(f"{host}:{port}", verdict, getattr(_CTX, "stage", "connect"), requested=getattr(_CTX, "url", None))
        raise LocationValueError(f"refused (internal_address): {host} → {verdict.detail}")
    last: OSError | None = None
    for family, kind, proto, _, addr in infos:
        sock = None
        try:
            sock = socket.socket(family, kind, proto)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            for opt in socket_options or ():
                sock.setsockopt(*opt)
            if isinstance(timeout, (int, float)):
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(addr)
            return sock
        except OSError as exc:
            last = exc
            if sock is not None:
                sock.close()
    raise last if last is not None else OSError("no address to connect to")


class _GuardMixin:
    def _new_conn(self) -> socket.socket:
        try:
            return guarded_connect(self._dns_host, self.port, self.timeout, self.source_address, self.socket_options)
        except socket.gaierror as exc:
            raise NameResolutionError(self.host, self, exc) from exc
        except TimeoutError as exc:
            raise ConnectTimeoutError(self, f"Connection to {self.host} timed out. (connect timeout={self.timeout})") from exc
        except OSError as exc:
            raise NewConnectionError(self, f"Failed to establish a new connection: {exc}") from exc


class _GuardHTTP(_GuardMixin, HTTPConnection):
    pass


class _GuardHTTPS(_GuardMixin, HTTPSConnection):
    pass


class _HTTPPool(HTTPConnectionPool):
    ConnectionCls = _GuardHTTP


class _HTTPSPool(HTTPSConnectionPool):
    ConnectionCls = _GuardHTTPS


class _GuardAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": _HTTPPool, "https": _HTTPSPool}

    def proxy_manager_for(self, proxy, **kwargs):           # a proxy would connect for us, unseen
        raise Refused(str(proxy), Verdict(False, "bad_host", "proxy not allowed"))


class SafeSession(requests.Session):
    def __init__(self, stage: str):
        super().__init__()
        self.stage = stage
        self.trust_env = False
        self.max_redirects = MAX_REDIRECTS
        adapter = _GuardAdapter(max_retries=0)
        self.mount("http://", adapter)
        self.mount("https://", adapter)

    def send(self, request, **kwargs):                      # called for the first request and for every redirect hop
        url = request.url or ""
        verdict = urlscreen.check(url)
        if not verdict:
            _refuse(url, verdict, self.stage, hop=getattr(_CTX, "url", None) if getattr(_CTX, "depth", 0) else None)
            raise Refused(url, verdict)
        first = not getattr(_CTX, "depth", 0)
        if first:
            _CTX.url, _CTX.stage = url, self.stage
        _CTX.depth = getattr(_CTX, "depth", 0) + 1
        try:
            return super().send(request, **kwargs)
        except LocationValueError as exc:                   # the connection guard (already logged there)
            raise Refused(url, Verdict(False, "internal_address", str(exc)[-80:])) from exc
        finally:
            _CTX.depth -= 1


def session(stage: str) -> SafeSession:
    return SafeSession(stage)


def read_capped(response: requests.Response, limit: int, chunk: int = 16_384, seconds: float = TOTAL_SECONDS) -> bytes:
    """The body up to ``limit`` decompressed bytes and ``seconds`` in total; the connection is closed afterwards."""
    raw = bytearray()
    end = time.monotonic() + seconds
    try:
        for part in response.iter_content(chunk):
            raw += part
            if len(raw) >= limit or time.monotonic() > end:
                break
    finally:
        getattr(response, "close", lambda: None)()
    return bytes(raw[:limit + chunk])


# --- the gate for the headless browser -------------------------------------------------------------

_GATE_SECONDS = 60.0


def _relay(a: socket.socket, b: socket.socket, seconds: float = _GATE_SECONDS) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        ready, _, _ = select.select([a, b], [], [], 5.0)
        if not ready:
            continue
        for src in ready:
            try:
                data = src.recv(65_536)
            except OSError:
                return
            if not data:
                return
            try:
                (b if src is a else a).sendall(data)
            except OSError:
                return


GATE_ERRORS: dict[str, int] = {}     # why the gate could not connect: exception + errno → count
GATE_PACE_S = 0.03                   # at most ≈ 33 new connections per second over all browser workers
GATE_UNREACHABLE = (101, 113)        # ENETUNREACH, EHOSTUNREACH: OUR line after a burst of new connections, not the site
GATE_HOLD_S = 12.0                   # all new connections wait this long after such an answer …
GATE_TRIES = 3                       # … and the refused one is tried again
_gate_lock = threading.Lock()
_gate_next = [0.0]


def _gate_wait(hold: float = 0.0) -> None:
    """One slot per GATE_PACE_S for a new connection; ``hold`` pushes every later slot back."""
    with _gate_lock:
        now = time.monotonic()
        if hold:
            _gate_next[0] = max(_gate_next[0], now + hold)
            return
        slot = max(now, _gate_next[0])
        _gate_next[0] = slot + GATE_PACE_S
    if slot > now:
        time.sleep(slot - now)


def _gate_connect(host: str, port: int) -> socket.socket:
    for attempt in range(GATE_TRIES):
        _gate_wait()
        try:
            return guarded_connect(host, port, 15.0)
        except OSError as exc:
            if exc.errno not in GATE_UNREACHABLE or attempt == GATE_TRIES - 1:
                raise
            GATE_ERRORS["waited (unreachable)"] = GATE_ERRORS.get("waited (unreachable)", 0) + 1
            _gate_wait(GATE_HOLD_S)
    raise OSError("unreachable")




class _GateHandler(socketserver.StreamRequestHandler):
    timeout = 20

    def _deny(self, target: str, verdict: Verdict) -> None:
        _refuse(target, verdict, "browser")
        self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")

    def handle(self) -> None:
        try:
            line = self.rfile.readline(8_192).decode("latin-1").strip()
            method, target, _version = line.split(" ", 2)
            head = []
            size = 0
            while True:
                h = self.rfile.readline(8_192)
                size += len(h)
                if h in (b"\r\n", b"\n", b"") or size > 65_536:
                    break
                head.append(h)
        except (ValueError, OSError):
            return
        _CTX.stage, _CTX.url = "browser", target
        try:
            if method.upper() == "CONNECT":
                host, _, port = target.rpartition(":")
                verdict = urlscreen.check(f"https://{host}:{port}/") if port.isdigit() else Verdict(False, "bad_host", target[:80])
                if not verdict:
                    return self._deny(target, verdict)
                up = _gate_connect(host.strip("[]"), int(port))
                self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            else:
                verdict = urlscreen.check(target)
                if not verdict:
                    return self._deny(target, verdict)
                from urllib.parse import urlsplit
                parts = urlsplit(target)
                up = _gate_connect(parts.hostname or "", parts.port or 80)
                path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
                keep = [h for h in head if not h.lower().startswith((b"proxy-", b"connection:"))]
                up.sendall(f"{method} {path} HTTP/1.1\r\n".encode("latin-1") + b"".join(keep) + b"Connection: close\r\n\r\n")
        except LocationValueError:
            self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            return None
        except OSError as exc:
            key = f"{type(exc).__name__} {exc.errno}"
            GATE_ERRORS[key] = GATE_ERRORS.get(key, 0) + 1
            self.wfile.write(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            return None
        try:
            self.wfile.flush()
            _relay(self.connection, up)
        finally:
            up.close()
        return None


class _GateServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class BrowserGate:
    """Local forward proxy on 127.0.0.1 (random port) that only connects to public addresses on port 80 / 443."""

    def __init__(self) -> None:
        self.server = _GateServer(("127.0.0.1", 0), _GateHandler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, name="geoextract-browser-gate", daemon=True).start()

    def flags(self) -> list[str]:
        """Chromium switches: everything through the gate (also loopback), nothing beside it."""
        return [f"--proxy-server=http://127.0.0.1:{self.port}", "--proxy-bypass-list=<-loopback>",
                "--disable-quic", "--dns-prefetch-disable", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--disable-extensions", "--disable-background-networking", "--disable-sync", "--disable-component-update",
                "--disable-default-apps", "--no-first-run", "--no-default-browser-check", "--no-pings",
                "--disable-client-side-phishing-detection", "--disable-domain-reliability", "--metrics-recording-only",
                "--deny-permission-prompts", "--disable-notifications", "--mute-audio",
                "--disable-features=Translate,MediaRouter,OptimizationHints,AutofillServerCommunication"]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


_GATE_LOCK = threading.Lock()


def browser_gate() -> BrowserGate:
    with _GATE_LOCK:
        gate = _STATE.get("gate")
        if not isinstance(gate, BrowserGate):
            gate = BrowserGate()
            _STATE["gate"] = gate
        return gate
