"""Die Papierindustrie — member companies (one table on one page)."""
import re

from bs4 import BeautifulSoup

import fl_b

URL = "https://www.papierindustrie.de/verband/mitgliedsunternehmen"
s = BeautifulSoup(fl_b.fetch("papier", URL), "lxml")
rows = []
print("tables:", len(s.select("div.product-result table")), "pagination:", [fl_b.clean(x.get_text(" "))[:60] for x in s.select(".pagination, .f3-widget-paginator")])
for tr in s.select("div.product-result table tbody tr"):
    td = tr.find_all("td")
    if len(td) < 2:
        continue
    nl = [fl_b.clean(x) for x in td[0].get_text("\n").split("\n") if fl_b.clean(x)]
    al = [fl_b.clean(x) for x in td[1].get_text("\n").split("\n") if fl_b.clean(x)]
    a = td[0].find("a", href=True)
    street = postcode = town = country = ""
    extra = {}
    for i, ln in enumerate(al):
        m = re.match(r"^(?:([A-Z]{1,3})-)?(\d{4,5})\s+(.+)$", ln)
        if m:
            postcode, town = m.group(2), m.group(3)
            country = "DE" if len(postcode) == 5 and not m.group(1) else (m.group(1) or "")
            street = " ".join(al[:i])
            if al[i + 1:]:
                extra["address_rest"] = " | ".join(al[i + 1:])
            break
    else:
        extra["address_as_shown"] = " | ".join(al)
    second = " | ".join(nl[1:])
    site = ""
    if second:
        extra["name_line_2"] = second
        if re.match(r"^(Werk|Standort|Betrieb|Niederlassung|Papierfabrik|Mill)\b", second):
            site = second
    rows.append({"member_name": nl[0] if nl else "", "site_name": site, "street": street,
                 "postcode": postcode, "town": town, "country": country,
                 "website": a["href"].strip() if a and a["href"].startswith("http") else "",
                 "source_url": URL, "extra": extra})
fl_b.write("papier", rows)
print("distinct names:", len({r["member_name"] for r in rows}))
for r in rows:
    if r["extra"] or not r["postcode"] or not r["website"]:
        print("check:", r["member_name"], "|", r["site_name"], "|", r["street"], "|", r["postcode"], r["town"], r["country"], "|", r["website"], r["extra"])
