"""Fachverband Biogas company members: full list (pages of 20) + one filtered list per criterion for the category."""
import re
import sys
from urllib.parse import quote, urljoin

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from bs4 import BeautifulSoup

from fetchlib_e import Fetcher, clean, write_members

BASE = "https://members.biogas.org/edcom/webfvb.nsf/id/DE_Alle_Firmen_sortiert_nach_Firma"
f = Fetcher("biogas", delay=1.0)
COUNTRY = {"D": "DE", "A": "AT", "CH": "CH", "NL": "NL", "I": "IT", "F": "FR", "B": "BE",
           "DK": "DK", "L": "LU", "PL": "PL", "CZ": "CZ", "GB": "GB", "S": "SE", "E": "ES",
           "FIN": "FI", "USA": "US"}


def cards(text, src):
    s = BeautifulSoup(text, "lxml")
    out = []
    for th in s.select("div.overview-firmen div.thumbnail"):
        h = th.find("h3")
        if not h:
            continue
        name = clean(h.get_text(" "))
        cap = th.find("div", class_="caption")
        ps = cap.find_all("p")
        street = postcode = town = country = ""
        addr_raw = ""
        if ps:
            parts = [clean(x) for x in ps[0].get_text("\n").split("\n") if clean(x)]
            addr_raw = " | ".join(parts)
            if parts:
                m = re.match(r"^([A-Z]{1,3})[ -]+([A-Z0-9][A-Z0-9 -]{2,8}?)\s+(\D.*)$", parts[0])
                m2 = re.match(r"^(\d{4,5})\s+(\D.*)$", parts[0])
                m3 = re.match(r"^([^\d\s]+)\s+(\d{4,6}(?: [A-Z]{2}(?= ))?)\s+(.+)$", parts[0])
                NAMES = {"niederlande": "NL", "österreich": "AT", "schweiz": "CH", "dänemark": "DK",
                         "belgien": "BE", "norwegen": "NO", "schweden": "SE", "china": "CN",
                         "frankreich": "FR", "italien": "IT", "luxemburg": "LU", "polen": "PL"}
                if m3 and len(m3.group(1)) > 3:
                    country = NAMES.get(m3.group(1).lower(), m3.group(1))
                    postcode, town = m3.group(2), m3.group(3)
                elif m:
                    country = COUNTRY.get(m.group(1), m.group(1))
                    postcode, town = m.group(2), m.group(3)
                elif m2:
                    postcode, town = m2.group(1), m2.group(2)
                else:
                    town = parts[0]
                if len(parts) > 1:
                    street = parts[1]
        site = ""
        for a in cap.find_all("a", href=True):
            if a["href"].startswith("http"):
                site = re.sub(r"^https?://(https?://)", r"\1", a["href"])
                if " " in site.strip():        # a page title typed into the address field
                    site = ""
                break
        desc = clean(" ".join(p.get_text(" ") for p in ps[1:]))
        logo = th.find("img")
        rid = ""
        if logo and logo.get("data-src"):
            m = re.search(r"CC~([0-9A-F]{32})", logo["data-src"])
            rid = m.group(1) if m else ""
        out.append({"member_name": name, "street": street, "postcode": postcode, "town": town,
                    "country": country, "website": site, "source_url": src,
                    "extra": {"description": desc, "address_as_shown": addr_raw, "record_id": rid}})
    starts = sorted(set(int(x) for x in re.findall(r"sDS01=(\d+)", text)))
    return out, starts


def walk(first_url, tag):
    """Follow the pager (start index in steps of 20) until a page has no cards."""
    rows = []
    start = 1
    known_max = 1
    while True:
        sep = "&" if "?" in first_url else "?Open&"
        url = first_url if start == 1 else first_url + sep + "sDS01=%d" % start
        t = f.get(url, name="%s_%04d.html" % (tag, start))
        if t is None:
            print("FAILED", url)
            break
        got, starts = cards(t, url)
        tries = 0
        while not got and start <= known_max and tries < 2:
            # an empty answer inside the announced range: fetch again (not kept on disk)
            f.path_for(url, "%s_%04d.html" % (tag, start)).unlink(missing_ok=True)
            import time
            time.sleep(5)
            t = f.get(url, name="%s_%04d.html" % (tag, start))
            got, starts = cards(t or "", url)
            tries += 1
            print("   retry of empty page", start, "->", len(got))
        rows.extend(got)
        if starts:
            known_max = max(known_max, max(starts))
        if len(got) < 20 and start >= known_max:
            break
        if not got:
            break
        start += 20
    return rows


first = f.get(BASE)
soup = BeautifulSoup(first, "lxml")
cats = [o.get("value") for o in soup.find("select", id="fldSelectCat").find_all("option")]
cats = [c for c in cats if c != "Alle"]

allrows = walk(BASE, "all")
print("full list:", len(allrows))

LIMIT = int(sys.argv[1]) if len(sys.argv) > 1 else len(cats)
bycat = {}
for i, c in enumerate(cats[:LIMIT]):
    url = BASE + "?open&l=DE&q=&t=" + quote(c, safe="") + "&sort=asc"
    slug = re.sub(r"[^A-Za-z0-9]+", "_", c)[:40]
    got = walk(url, "cat_%02d_%s" % (i, slug))
    print("  %-60s %d" % (c, len(got)))
    for r in got:
        if (r["member_name"], r["postcode"]) not in {(a["member_name"], a["postcode"]) for a in allrows}:
            allrows.append(r)
        bycat.setdefault((r["member_name"], r["postcode"]), []).append(clean(c))

GROUPS = {"1": "Planung / Komplettanbieter", "2": "Anlagenkomponenten", "3": "Landtechnik / Substrat",
          "4": "Dienstleistung / Beratung", "5": "Bildung / Forschung / Verbände", "6": "Export-Regionen"}
seen = set()
rows = []
for r in allrows:
    k = (r["member_name"], r["postcode"])
    if k in seen:
        continue
    seen.add(k)
    cs = bycat.get(k, [])
    r["category"] = " | ".join(c for c in cs if not c.startswith("6."))
    r["extra"]["export_regions"] = [c for c in cs if c.startswith("6.")]
    r["extra"]["main_groups"] = sorted(set(GROUPS[c[0]] for c in cs if c[0] in GROUPS and c[0] != "6"))
    r["membership_type"] = "Firmenmitglied"
    rows.append(r)
missing = [k for k in bycat if k not in seen]
print("unique", len(rows), "| firms seen only in a filtered list:", len(missing), missing[:5])
write_members("biogas", rows)
f.summary()
