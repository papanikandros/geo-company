"""Wirtschaftsvereinigung Stahl — member companies (one page) + plant sites (the map's public data request)."""
import collections
import json
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup

import fl_b

U1 = "https://www.wvstahl.de/unternehmen/"
U2 = "https://www.wvstahl.de/standorte/"
API = "https://www.wvstahl.de/wp-json/mapsvg/v1/objects/objects_1"


def host(u):
    h = urlparse(u if "//" in u else "//" + u).netloc.lower()
    h = re.sub(r"^www\.", "", h)
    p = h.split(".")
    return ".".join(p[-2:]) if len(p) >= 2 else h


rows = []
s = BeautifulSoup(fl_b.fetch("stahl", U1), "lxml")
for li in s.select("ul.loop-unternehmen > li"):
    def one(c):
        x = li.select_one("span." + c)
        return fl_b.clean(x.get_text(" ").replace("\xad", "")) if x else ""
    ort = one("unternehmen-ort")
    m = re.match(r"^(?:CH-)?(\d{4,5})\s+(.+)$", ort)
    swiss = ort.startswith("CH-")
    a = li.select_one("span.unternehmen-web a[href]")
    known = {"unternehmen-title", "unternehmen-ort", "unternehmen-web"}
    other = {" ".join(x.get("class", [])): fl_b.clean(x.get_text(" ")) for x in li.select("div.wrapper-text span")
             if not set(x.get("class", [])) & known and fl_b.clean(x.get_text(" "))}
    rows.append({"member_name": one("unternehmen-title"), "postcode": m.group(1) if m else "",
                 "town": m.group(2) if m else ort, "country": "CH" if swiss else ("DE" if m and len(m.group(1)) == 5 else ""),
                 "website": a["href"].strip() if a else "", "membership_type": "Mitgliedsunternehmen",
                 "source_url": U1, "extra": {"row_kind": "company", **other}})
ncomp = len(rows)
by_host = collections.defaultdict(list)
for r in rows:
    if r["website"]:
        by_host[host(r["website"])].append(r["member_name"])

s2 = BeautifulSoup(fl_b.fetch("stahl", U2), "lxml")
txt = s2.get_text("\n", strip=True)
for ln in txt.split("\n"):
    if ln.startswith("*") or "Mitglied" in ln and "*" in ln:
        print("footnote on the sites page:", ln[:300])

items, page = [], 1
while True:
    j = json.loads(fl_b.fetch("stahl", API + ("" if page == 1 else f"?page={page}"), ext="json"))
    items += j["items"]
    print("sites page", page, "items", len(j["items"]), "hasMore", j.get("hasMore"))
    if not j.get("hasMore") or not j["items"] or page > 30:
        break
    page += 1
ids = set()
for it in items:
    if it["id"] in ids:
        continue
    ids.add(it["id"])
    title = fl_b.clean(it.get("title", ""))
    ad = (it.get("location") or {}).get("address") or {}
    desc = [fl_b.clean(x) for x in re.split(r"<br\s*/?>|\n", it.get("description") or "") if fl_b.clean(x)]
    street = postcode = town = ""
    for i, ln in enumerate(desc):
        m = re.match(r"^(\d{5})\s+(.+)$", ln)
        if m:
            postcode, town, street = m.group(1), m.group(2), " ".join(desc[:i])
            break
        m = re.match(r"^([A-Za-zÄÖÜäöüß. -]+)\s(\d{5})$", ln)
        if m:
            postcode, town, street = m.group(2), m.group(1), " ".join(desc[:i])
            break
    if not postcode:
        postcode = ad.get("postal_code", "") or ad.get("zip", "")
        town = ad.get("locality", "")
        street = fl_b.clean(f"{ad.get('route', '')} {ad.get('street_number', '')}")
    link = (it.get("link") or "").strip()
    comp = by_host.get(host(link), []) if link else []
    gp = (it.get("location") or {}).get("geoPoint") or {}
    extra = {"row_kind": "site", "map_id": it["id"], "lat": gp.get("lat"), "lon": gp.get("lng"),
             "map_address": ad.get("formatted", ""), "description_as_shown": " | ".join(desc),
             "marked_as_member_on_map": title.endswith("*")}
    member = title.rstrip("*").strip()
    if comp and member not in comp:
        extra["member_companies_with_same_website"] = comp
    rows.append({"member_name": member, "site_name": member, "street": street, "postcode": postcode, "town": town,
                 "state": ad.get("administrative_area_level_1", ""), "country": ad.get("country_short", "") or "DE",
                 "website": link, "category": " | ".join(c.get("label", "") for c in it.get("category") or []),
                 "membership_type": "Standort eines Mitgliedsunternehmens" if title.endswith("*")
                 else "Standort ohne Mitgliedskennzeichen",
                 "source_url": U2, "extra": extra})
fl_b.write("stahl", rows)
print("companies", ncomp, "sites", len(rows) - ncomp)
print(collections.Counter(r["category"] for r in rows[ncomp:]))
for r in rows[:3] + rows[ncomp:]:
    print(r["member_name"], "|", r.get("site_name", ""), "|", r.get("street", ""), "|", r["postcode"], r["town"], "|", r["state"], "|", r["website"], "|", r["category"], "|", r["extra"].get("company_by", ""))
