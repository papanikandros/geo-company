"""AGFW (district heating association) member companies: paged table, page chosen by the list's own form."""
import html
import re
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from bs4 import BeautifulSoup

from fetchlib_e import Fetcher, clean, write_members

START = "https://www.agfw.de/mitgliedschaft/mitgliedsunternehmen"
f = Fetcher("agfw", delay=1.0)
first = f.get(START)
soup = BeautifulSoup(first, "lxml")
form = soup.find("form", id="searchForm")
action = "https://www.agfw.de" + html.unescape(form["action"])
base = {}
for inp in form.find_all(["input", "select"]):
    n = inp.get("name")
    if not n or inp.get("type") == "checkbox":
        continue
    base[n] = inp.get("value", "") if inp.name == "input" else ""
print("form fields:", [k.split("pi1")[-1] for k in base])
last = max(int(a["data-page"]) for a in soup.select("a.CustomPagination"))
print("pages:", last)


def rows_of(text, src):
    s = BeautifulSoup(text, "lxml")
    out = []
    for tr in s.select("table#mitgliedsunternehmen-tabelle tbody tr"):
        tds = tr.find_all("td")
        if len(tds) < 4:
            continue
        a = tds[0].find("a", href=True)
        site = a["href"] if a and a["href"].startswith("http") else ""
        raw = tds[0].get_text("\n")
        lines = [clean(x) for x in raw.split("\n") if clean(x)]
        town = clean(tds[1].get_text(" "))
        state = clean(tds[2].get_text(" "))
        country = "DE"
        if state == "Ausland":
            m = re.search(r"\(([^)]+)\)\s*$", town)
            shown = m.group(1) if m else ""
            codes = {"Österreich": "AT", "Salzburg": "AT", "Schweiz": "CH", "Luxemburg": "LU",
                     "Dänemark": "DK", "Estland": "EE", "Schweden": "SE", "Italien": "IT",
                     "Finnland": "FI", "Berlgien": "BE", "Belgien": "BE", "Niederlande": "NL",
                     "Frankreich": "FR", "Polen": "PL", "Tschechien": "CZ"}
            country = codes.get(shown, shown)
            if m and shown in codes:
                town = clean(town[:m.start()])
            state = ""
        out.append({"member_name": " ".join(lines), "town": town, "state": state,
                    "country": country, "website": site,
                    "membership_type": clean(tds[3].get_text(" ")),
                    "source_url": src, "extra": {"name_lines": lines if len(lines) > 1 else ""}})
    return out


rows = rows_of(first, START)
per_page = [len(rows)]
for p in range(2, last + 1):
    data = dict(base)
    data["tx_agfwmitgliedsunternehmen_pi1[data][page]"] = str(p)
    t = f.post(action, data, "all_page_%02d.html" % p)
    if t is None:
        print("page failed", p)
        continue
    r = rows_of(t, START + " (page %d)" % p)
    per_page.append(len(r))
    rows.extend(r)
print("rows per page:", per_page)
seen = set()
uniq = []
for r in rows:
    k = (r["member_name"], r["town"])
    if k in seen:
        continue
    seen.add(k)
    uniq.append(r)
print("rows", len(rows), "unique", len(uniq))
write_members("agfw", uniq)
f.summary()
