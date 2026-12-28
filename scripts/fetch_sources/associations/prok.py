"""pro-K Industrieverband langlebige Kunststoffprodukte — member list (one page)."""
import re

from bs4 import BeautifulSoup

import fl_b

URL = "https://www.pro-kunststoff.de/ueber-uns/mitglieder.html"
s = BeautifulSoup(fl_b.fetch("prok", URL), "lxml")
rows = []
for h in s.find_all("h4"):
    box = h.parent
    ps = box.find_all("p")
    if not ps:
        continue
    name = fl_b.clean(h.get_text(" "))
    lines = [fl_b.clean(x) for x in ps[0].get_text("\n").split("\n") if fl_b.clean(x)]
    street = postcode = town = country = ""
    extra = {}
    for i, ln in enumerate(lines):
        m = re.match(r"^(?:([A-Z]{1,3})\s*[- ]\s*)?(\d{4,5})\s+(.+)$", ln)
        if m:
            cc, postcode, town = m.group(1) or "", m.group(2), m.group(3)
            country = {"D": "DE", "": "DE", "A": "AT", "CH": "CH", "NL": "NL", "B": "BE", "F": "FR",
                       "L": "LU", "I": "IT", "DK": "DK", "PL": "PL", "CZ": "CZ"}.get(cc, cc)
            mm = re.match(r"^([A-Z]{2})\s+(.+)$", town)
            if country == "NL" and mm:
                postcode, town = postcode + " " + mm.group(1), mm.group(2)
            street = " ".join(lines[:i])
            if lines[i + 1:]:
                extra["address_rest"] = " | ".join(lines[i + 1:])
            break
    else:
        extra["address_as_shown"] = " | ".join(lines)
    a = box.find("a", href=True)
    rows.append({"member_name": name, "street": street, "postcode": postcode, "town": town,
                 "country": country, "website": a["href"].strip() if a else "",
                 "source_url": URL, "extra": extra})
fl_b.write("prok", rows)
for r in rows:
    if not r["postcode"] or not r["website"] or r["country"] != "DE":
        print("check:", r)
