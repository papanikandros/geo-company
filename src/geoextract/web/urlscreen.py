"""URL screen: every address is tested BEFORE it is requested.

The addresses this package fetches come from open data (OpenStreetMap, Overture), from
search results and from links on fetched pages. Anyone can plant an address there that is
not a website but an attack: a request that makes OUR machine probe a third party's server
for its internal files (`?T=/proc/self/environ`), a database or script fragment, or an
address that points into our own network. Such an address must never be requested without
our knowledge.

`check(url)` is a pure function (no network). An address that fails is not requested; the
caller records it with `record(...)` in `web/url_screen_log.jsonl` (one JSON line per
refused address: time, stage, address, rule, matched text, row context), so every refusal
can be analysed later. Nothing is dropped silently.

Three layers use it:
1. this module — the form of the address (scheme, host, port, path and query);
2. `safefetch.SafeSession` — the same test on every redirect hop, plus a test of the
   address the socket really connects to (a public name may resolve to an internal one);
3. `safefetch` limits on what an answer may do (size, time, content type).

Rule ids (the `rule` field of a refusal):
  scheme, credentials, bad_host, ip_literal, internal_host, odd_port, too_long,
  control_char, backslash, traversal, sensitive_file, wrapper, null_byte, overlong,
  script, sql, command, template, crlf, inner_url
"""
from __future__ import annotations

import ipaddress
import json
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

__all__ = ["ALLOWED_PORTS", "ATTACK_RULES", "LOG_NAME", "MAX_URL", "Verdict", "check", "check_host", "is_public_ip",
           "log_path", "record", "severity"]

MAX_URL = 2000
ALLOWED_PORTS = (None, 80, 443)
LOG_NAME = "url_screen_log.jsonl"
DECODE_ROUNDS = 3           # an attack string is often encoded twice (%252e%252e)
# "attack": the address carries a payload or points into a private network — look at every one of them.
# everything else is "malformed": broken or unusual, refused all the same, usually harmless.
ATTACK_RULES = frozenset({"traversal", "sensitive_file", "wrapper", "null_byte", "script", "sql", "command", "template",
                          "inner_url", "internal_address", "internal_host", "credentials", "redirect_internal"})


def severity(rule: str) -> str:
    return "attack" if rule in ATTACK_RULES else "malformed"

# names that never belong to a public website
_INTERNAL_SUFFIX = (".localhost", ".local", ".localdomain", ".internal", ".intranet", ".lan", ".home", ".corp",
                    ".home.arpa", ".test", ".example", ".invalid", ".onion", ".i2p", ".arpa")
_INTERNAL_NAME = {"localhost", "localhost.localdomain", "broadcasthost", "ip6-localhost", "ip6-loopback",
                  "metadata", "metadata.google.internal", "instance-data", "kubernetes.default.svc"}
_HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_NUMERIC_PART = re.compile(r"^(0x[0-9a-f]+|\d+)$")

_CMD = r"cat|ls|id|whoami|wget|curl|nc|ncat|bash|sh|zsh|ping|uname|powershell|pwsh|cmd|python\d?|perl|php|nslookup|sleep|rm|chmod|echo|touch|tftp|certutil"
# every rule is tried on each decoding layer of path + query + fragment (lower case)
_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("null_byte", re.compile(r"\x00")),
    ("crlf", re.compile(r"[\r\n]")),
    ("control_char", re.compile(r"[\x01-\x08\x0b\x0c\x0e-\x1f\x7f]")),
    # exactly two dots as a path step; "…/vor.../…" and "/.../" are shortened addresses from search results
    ("traversal", re.compile(r"(?:^|[/\\=?&;,:])\.\.(?:[/\\;]|$)|\.\.[/\\](?:\.\.|etc|proc|var|usr|home|root|windows|boot)\b")),
    ("sensitive_file", re.compile(
        r"/etc/(?:passwd|shadow|group|hosts|issue|motd|sudoers|ssh/)|/proc/(?:self|\d+|version|cpuinfo)\b|/var/log/|"
        r"/root/\.|boot\.ini\b|win\.ini\b|[/\\]windows[/\\]system32|[/\\]winnt[/\\]|\.htpasswd\b|\.htaccess\b|"
        r"wp-config\.php|/\.env(?:\b|$)|/\.git(?:/|$)|/\.svn/|/\.ssh/|\bid_[rd]sa\b|/\.aws/|/\.docker/|"
        r"/web-inf/|/meta-inf/|c:[/\\]|\bphpinfo\s*\(")),
    ("wrapper", re.compile(
        r"\b(?:php|file|gopher|dict|ftp|sftp|tftp|ldaps?|jar|expect|zip|phar|glob|ssh2|rar|ogg|netdoc|smb|rmi|dns|iiop)://|"
        r"\bdata:[a-z/+.-]*[;,]|\bphp:(?:input|filter|stdin)")),
    ("script", re.compile(
        r"<\s*/?\s*(?:script|img|svg|iframe|body|object|embed|video|audio|link|meta|style|form|input|details|marquee|a\s)[^a-z]|"
        r"\b(?:java|vb|live)script\s*:|\bon(?:error|load|click|mouseover|focus|toggle|start|begin|pageshow)\s*=|"
        r"document\s*\.\s*(?:cookie|domain|write|location)|\b(?:alert|prompt|confirm|eval)\s*[(`]|"
        r"string\s*\.\s*fromcharcode|\bsrcdoc\s*=|expression\s*\(")),
    ("sql", re.compile(
        r"\bunion(?:[\s+]|/\*.*?\*/)+(?:all(?:[\s+]|/\*.*?\*/)+)?select\b|\bselect[\s+(*].{0,80}[\s+)*]from[\s+(]|"
        r"\binformation_schema\b|\b(?:sleep|benchmark|pg_sleep|load_file|extractvalue|updatexml|char|concat_ws)\s*\(|"
        r"\bwaitfor[\s+]+delay\b|\bxp_cmdshell\b|\binto[\s+]+(?:out|dump)file\b|"
        r"['\"][\s+]*(?:or|and|\|\||&&)[\s+]*['\"]?\w+['\"]?[\s+]*(?:=|like)|\b(?:or|and)[\s+]+\d+[\s+]*=[\s+]*\d+|"
        r";[\s+]*(?:drop|insert|update|delete|alter|create|truncate|exec|declare)[\s+]|['\"][\s+]*(?:--|#|/\*)|"
        r"\border[\s+]+by[\s+]+\d+[\s+]*(?:--|#)")),
    ("command", re.compile(
        # a command word after ; | && must be followed by a blank (";sh" alone is a list value: "provider=ni;sh")
        rf"(?:;|\||&&|\n)[\s+]*(?:{_CMD})[\s+]|(?:;|\||&&)[\s+]*(?:whoami|uname|nslookup|powershell|certutil)\b|"
        rf"\$\([^)]{{1,200}}\)|`[\s+]*(?:{_CMD})\b[^`]{{0,200}}`|/bin/(?:ba|z|da)?sh\b|"
        r"\bcmd(?:\.exe)?[\s+]*/c\b|\$\{ifs\}|\$ifs\b|>\s*/dev/(?:tcp|null)|\bbase64[\s+]+-d\b")),
    ("template", re.compile(
        r"\$\{[^}]{0,200}\}|\{\{.{0,200}?\}\}|<%.{0,200}?%>|#\{[^}]{1,200}\}|\{%.{0,200}?%\}|\*\{[^}]{1,200}\}")),
)
_OVERLONG = re.compile(r"%c0%a[ef]|%c0%2[ef]|%c1%[19]c|%e0%80%a[ef]|%f0%80%80%a[ef]|%u(?:002[ef]|ff0[ef]|2215|2216)|%25(?:25)*(?:2e|2f|5c|00|0a|0d)", re.IGNORECASE)
_INNER_URL = re.compile(r"https?:/{1,2}([^/\s?#&\"'<>]+)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Verdict:
    ok: bool
    rule: str = ""
    detail: str = ""        # the matched text, shortened — never the whole address twice

    def __bool__(self) -> bool:
        return self.ok


_OK = Verdict(True)


def is_public_ip(value: str) -> bool:
    """A globally routable unicast address. Everything else (loopback, private, link-local
    incl. cloud metadata 169.254.169.254, carrier NAT, multicast, reserved, unspecified,
    IPv4 hidden in IPv6) is internal."""
    try:
        ip = ipaddress.ip_address(value.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if inner is None and ip in ipaddress.ip_network("64:ff9b::/96"):       # NAT64
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            return is_public_ip(str(inner))
    return bool(ip.is_global) and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local
                                       or ip.is_private or ip.is_unspecified)


def _ip_like(host: str) -> bool:
    """IPv4 / IPv6 literal in any spelling a resolver accepts: dotted, one integer, hex, octal."""
    h = host.strip("[]")
    try:
        ipaddress.ip_address(h.split("%")[0])
        return True
    except ValueError:
        pass
    if ":" in h:
        return True
    parts = h.rstrip(".").split(".")
    return 1 <= len(parts) <= 4 and all(_NUMERIC_PART.match(p) for p in parts)


def check_host(host: object) -> Verdict:
    """The host alone (for the stages that build `https://host/` themselves)."""
    if not isinstance(host, str) or not host.strip():
        return Verdict(False, "bad_host", "empty")
    h = host.strip().lower().rstrip(".")
    if _ip_like(h):
        return Verdict(False, "ip_literal", h[:80])
    try:
        h = h.encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        return Verdict(False, "bad_host", h[:80])
    if h in _INTERNAL_NAME or h.endswith(_INTERNAL_SUFFIX) or "." not in h:
        return Verdict(False, "internal_host", h[:80])
    if not _HOST_RE.match(h):
        return Verdict(False, "bad_host", h[:80])
    return _OK


def _layers(text: str) -> list[str]:
    """The text as written and after each round of percent-decoding (lower case)."""
    out = [text.lower()]
    cur = text
    for _ in range(DECODE_ROUNDS):
        nxt = unquote(cur, errors="replace")
        if nxt == cur:
            break
        out.append(nxt.lower())
        cur = nxt
    plus = out[-1].replace("+", " ")
    if plus != out[-1]:
        out.append(plus)
    return out


def check(url: object) -> Verdict:
    """Is this address safe to request? Pure, no network."""
    if not isinstance(url, str) or not url.strip():
        return Verdict(False, "bad_host", "empty")
    raw = url.strip()
    if len(raw) > MAX_URL:
        return Verdict(False, "too_long", str(len(raw)))
    bad = re.search(r"[\x00-\x20\x7f]", raw)
    if bad:
        return Verdict(False, "crlf" if bad.group() in "\r\n" else "control_char", repr(bad.group()))
    if "\\" in raw:
        return Verdict(False, "backslash", raw[max(0, raw.index("\\") - 20):raw.index("\\") + 20])
    try:
        parts = urlsplit(raw)
        port = parts.port
        host = parts.hostname
    except ValueError as exc:
        return Verdict(False, "bad_host", str(exc)[:80])
    if parts.scheme.lower() not in ("http", "https"):
        return Verdict(False, "scheme", parts.scheme[:20] or "none")
    if "@" in parts.netloc:
        return Verdict(False, "credentials", "user info before the host")
    verdict = check_host(host)
    if not verdict:
        return verdict
    if port not in ALLOWED_PORTS:
        return Verdict(False, "odd_port", str(port))
    rest = "?".join(x for x in (parts.path, parts.query) if x) + ("#" + parts.fragment if parts.fragment else "")
    if not rest or rest == "/":
        return _OK
    m = _OVERLONG.search(rest)
    if m:
        return Verdict(False, "overlong", m.group()[:80])
    for layer in _layers(rest):
        for rule, pattern in _RULES:
            m = pattern.search(layer)
            if m:
                return Verdict(False, rule, m.group()[:80])
        for inner in _INNER_URL.finditer(layer):          # an address inside the address (redirect / proxy parameter)
            inner_host = inner.group(1).split("@")[-1].split(":")[0]
            if inner_host and not check_host(inner_host) and check_host(inner_host).rule in ("ip_literal", "internal_host"):
                return Verdict(False, "inner_url", inner.group()[:80])
    return _OK


_LOCK = threading.Lock()


def log_path(data_root: Path) -> Path:
    path = Path(data_root) / "geoextract" / "web" / LOG_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def record(log: Path | None, url: object, verdict: Verdict, stage: str, **context: object) -> None:
    """Append one refused address to the log (thread-safe). `context`: row id, source, the page a link came from …"""
    if log is None:
        return
    line = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "stage": stage, "severity": severity(verdict.rule),
            "rule": verdict.rule, "detail": verdict.detail,
            "url": (url if isinstance(url, str) else repr(url))[:MAX_URL + 200]}
    line.update({k: (v if isinstance(v, (str, int, float, bool)) or v is None else str(v)) for k, v in context.items()})
    with _LOCK, open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")
