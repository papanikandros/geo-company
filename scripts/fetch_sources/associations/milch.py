"""Milchindustrie-Verband — member directory (one page, one entry per seat / plant)."""
import collections
import re

from bs4 import BeautifulSoup

import fl_b

URL = "https://milchindustrie.de/ueber-uns/unsere-mitglieder/"
s = BeautifulSoup(fl_b.fetch("milch", URL), "lxml")
rows = []
kinds = collections.Counter()
items = s.select("#member-list li.main-li")
for li in items:
    cls = [c for c in li.get("class", []) if c not in ("closed", "main-li", "open")]
    typ = li.get("data-type", "")
    kinds[(" ".join(cls), typ)] += 1
    name = fl_b.clean(li.find("button", class_="company-name").get_text(" "))

    def one(sel):
        x = li.select_one("ul.info > li." + sel)
        return fl_b.clean(x.get_text(" ")) if x else ""
    place = one("place-postcode")
    m = re.match(r"^(?:([A-Z]{1,3})-)?(\d{4,5}(?:\s?[A-Z]{2}(?=\s))?)\s+(.+)$", place)
    postcode, town = (m.group(2), m.group(3)) if m else ("", place)
    state = li.get("data-state", "")
    country = "DE" if state and state != "Sonstige" and re.fullmatch(r"\d{5}", postcode) else ""
    hp = li.select_one("ul.info li.homepage a[href]")
    cats = [fl_b.clean(x.get_text(" ")) for x in li.select("ul.info > li.categories") if "title" not in x.get("class", [])]
    cats = [c.strip() for c in ", ".join(cats).split(",") if c.strip()]
    known = {"title", "street", "place-postcode", "phone", "email", "homepage", "categories", "fax"}
    other = {}
    for x in li.select("ul.info > li"):
        c = set(x.get("class", []))
        if not c & known and fl_b.clean(x.get_text(" ")):
            other["/".join(sorted(c)) or "line"] = fl_b.clean(x.get_text(" "))
    extra = {"site_type": typ, "entry_class": " ".join(cls), "entry_id": li.get("data-id", ""), **other}
    if li.select("li.main-li"):
        extra["has_nested_entries"] = True
    rows.append({"member_name": name, "street": one("street"), "postcode": postcode, "town": town,
                 "state": "" if state == "Sonstige" else state, "country": country,
                 "website": hp["href"].strip() if hp else "", "category": " | ".join(cats),
                 "membership_type": "Förderer" if "Förderer" in typ else "Mitglied",
                 "source_url": URL, "extra": extra})
print(kinds)
fl_b.write("milch", rows)
print("distinct names:", len({r["member_name"] for r in rows}))
for r in rows:
    if not r["postcode"] or not r["country"]:
        print("check:", r["member_name"], "|", r["street"], "|", r["postcode"], r["town"], "|", r["state"], r["extra"])
