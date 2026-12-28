"""bvse (recycling and waste association) members: list pages of 15, one profile per member,
and one filtered list per material group for the category.

usage: bvse.py [list|profiles|filters|all] [limit]
"""
import html
import re
import sys
from urllib.parse import quote, urljoin

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from bs4 import BeautifulSoup

from fetchlib_e import Fetcher, clean, write_members

BASE = "https://www.bvse.de/ueber-uns/mitglieder.html"
MODE = sys.argv[1] if len(sys.argv) > 1 else "all"
LIMIT = int(sys.argv[2]) if len(sys.argv) > 2 else 10 ** 6
f = Fetcher("bvse", delay=1.0)
STATE = {"Freistaat Bayern": "Bayern", "Hansestadt Bremen": "Bremen", "Hansestadt Hamburg": "Hamburg",
         "Freistaat Sachsen": "Sachsen", "Freistaat Thüringen": "Thüringen"}
GERMAN = {"Baden-Württemberg", "Bayern", "Berlin", "Brandenburg", "Bremen", "Hamburg", "Hessen",
          "Mecklenburg-Vorpommern", "Niedersachsen", "Nordrhein-Westfalen", "Rheinland-Pfalz",
          "Saarland", "Sachsen", "Sachsen-Anhalt", "Schleswig-Holstein", "Thüringen"}
FOREIGN = {"Niederlande": "NL", "Österreich": "AT", "Schweiz": "CH", "Tschechien": "CZ",
           "Luxemburg": "LU"}
CC = {"D": "DE", "A": "AT", "NL": "NL", "CH": "CH", "CZ": "CZ", "L": "LU", "B": "BE"}


def list_rows(text):
    s = BeautifulSoup(text, "lxml")
    out = []
    for a in s.select("a.joodb_titlelink"):
        tr = a.find_parent("tr")
        td = tr.find("td", class_="odd") if tr else None
        region = ""
        place = ""
        if td:
            sm = td.find("span", class_="small")
            region = clean(sm.get_text(" ")) if sm else ""
            if sm:
                sm.extract()
            place = clean(td.get_text(" "))
        href = urljoin(BASE, html.unescape(a["href"]))
        m = re.search(r"/mitglieder/(\d+)-", href)
        out.append({"id": m.group(1) if m else href, "name": clean(a.get_text(" ")), "href": href,
                    "place": place, "region": region})
    m = re.search(r"Ergebnisse\s+\d+\s*[–-]\s*\d+\s+von\s+(\d+)", text)
    total = int(m.group(1)) if m else None
    return out, total


def walk(fetcher, first_url, tag, expect=None):
    """Read a list and all its further pages (start = 15, 30, …)."""
    rows = []
    t = fetcher.get(first_url, name="%s_0000.html" % tag)
    if t is None:
        return rows, None
    got, total = list_rows(t)
    rows.extend(got)
    if total is None:
        total = len(got)
    start = 15
    while start < total:
        t = fetcher.get(BASE + "?start=%d" % start, name="%s_%04d.html" % (tag, start))
        if t is None:
            print("   FAILED", tag, start)
            start += 15
            continue
        got, tot2 = list_rows(t)
        if tot2 is not None and tot2 != total:
            print("   WARNING %s start %d: total changed %s -> %s" % (tag, start, total, tot2))
        rows.extend(got)
        start += 15
    return rows, total


# ---- 1. full list -------------------------------------------------------------------------
first = f.get(BASE, name="all_0000.html")
soup = BeautifulSoup(first, "lxml")
mats = [(o.get("value"), re.sub(r"\s*\(\d+\)\s*$", "", o.get_text()), int(re.search(r"\((\d+)\)", o.get_text()).group(1)))
        for o in soup.find("select", id="gs_Rohstoffgruppe").find_all("option") if o.get("value")]
members, total = walk(f, BASE, "all")
ids = {}
for mb in members:
    ids.setdefault(mb["id"], mb)
print("full list: %d entries, %d distinct ids, stated %s" % (len(members), len(ids), total))
if MODE == "list":
    f.summary()
    sys.exit()

# ---- 2. profiles --------------------------------------------------------------------------
prof = {}
if MODE in ("profiles", "all", "build"):
    for i, (mid, mb) in enumerate(ids.items()):
        if i >= LIMIT:
            break
        t = f.get(mb["href"], name="profile_%s.html" % mid)
        if t is None:
            continue
        s = BeautifulSoup(t, "lxml")
        box = s.find(id="myfield")
        if not box:
            continue
        d = {"name": clean(box.find("h3").get_text(" ")) if box.find("h3") else ""}
        ad = box.find("address")
        d["addr"] = [clean(x) for x in ad.get_text("\n").split("\n") if clean(x)] if ad else []
        site = ""
        for dt in box.find_all("dt"):
            if "Internet" in dt.get_text():
                dd = dt.find_next_sibling("dd")
                a = dd.find("a", href=True) if dd else None
                if a:
                    site = a["href"]
                    if site.startswith("//"):
                        site = "https:" + site
                elif dd:
                    site = clean(dd.get_text(" "))
        site = clean(site).split(" ")[0] if site else ""
        if site and not site.startswith("http"):
            site = "https://" + site.lstrip("/")
        if re.match(r"^https?:/*$", site):
            site = ""
        d["site"] = site
        prof[mid] = d
        if (i + 1) % 100 == 0:
            print("  profiles done:", i + 1, flush=True)
    print("profiles read:", len(prof))

# ---- 3. material filters ------------------------------------------------------------------
bymat = {}
if MODE in ("filters", "all", "build"):
    for j, (val, label, count) in enumerate(mats):
        if j >= LIMIT:
            break
        ff = Fetcher("bvse", delay=1.0)       # own session per filter: the list keeps its filter in the session
        ff.last = f.last
        url = (BASE + "?option=com_joodb&view=catalog&format=html&reset=false&Itemid=326&"
               + quote("gs[Rohstoffgruppe][]") + "=" + quote(val, safe=""))
        slug = re.sub(r"[^A-Za-z0-9]+", "_", label.replace("–", "-")).strip("_")
        rows, tot = walk(ff, url, "mat_%02d_%s" % (j, slug))
        f.last = ff.last
        f.requests += ff.requests
        f.bytes += ff.bytes
        f.failed += ff.failed
        got = {r["id"] for r in rows}
        flag = "" if (tot == count and len(got) == count) else "   <-- MISMATCH"
        print("  %-40s option %4d, page says %s, read %4d%s" % (label, count, tot, len(got), flag), flush=True)
        if tot == total and count != total:
            print("     filter not applied (same total as the full list) - skipped")
            continue
        for mid in got:
            bymat.setdefault(mid, []).append(clean(label))

# ---- 4. table -----------------------------------------------------------------------------
rows = []
for mid, mb in ids.items():
    p = prof.get(mid, {})
    addr = p.get("addr", [])
    street = postcode = town = country = ""
    region = mb["region"]
    place = mb["place"]
    zipline = None
    for k, line in enumerate(addr):
        if re.match(r"^[A-Z]{0,2}[- ]?(\d{4,5}|\d{3} \d{2})\b", line):
            zipline = k
            break
    if zipline is not None:
        street = " ".join(addr[:zipline])
        place = addr[zipline]
        if addr and len(addr[-1]) <= 3 and addr[-1].isalpha():
            country = CC.get(addr[-1].upper(), addr[-1].upper())
    m = re.match(r"^(?:[A-Z]{1,2}[- ])?(\d{3} \d{2}|\d{4,5})\s+(.+)$", place)
    if m:
        postcode, town = m.group(1), m.group(2)
        mm = re.match(r"^([A-Z]{2})\s+(.+)$", town)
        if mm and region in FOREIGN:
            postcode, town = postcode + " " + mm.group(1), mm.group(2)
    else:
        town = place
    state = STATE.get(region, region)
    if state in GERMAN:
        country = country or "DE"
    else:
        country = FOREIGN.get(region, country)
        state = ""
    rows.append({"member_name": p.get("name") or mb["name"], "street": street, "postcode": postcode,
                 "town": town, "state": state, "country": country, "website": p.get("site", ""),
                 "category": " | ".join(sorted(bymat.get(mid, []))),
                 "profile_url": mb["href"].replace("?ml=1", ""), "source_url": BASE,
                 "extra": {"member_id": mid, "region_as_shown": region,
                           "address_as_shown": " | ".join(addr),
                           "name_on_list": mb["name"] if p.get("name") and p["name"] != mb["name"] else ""}})
if MODE in ("all", "build"):
    write_members("bvse", rows)
f.summary()
