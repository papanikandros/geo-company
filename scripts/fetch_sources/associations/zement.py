"""VDZ (Verein Deutscher Zementwerke) — member list (one page)."""
import re

from bs4 import BeautifulSoup

import fl_b

URL = "https://www.vdz-online.de/mitglieder"
s = BeautifulSoup(fl_b.fetch("zement", URL), "lxml")
rows = []
for d in s.select("div.members_details"):
    head = d.find_previous(["h2", "h3"])
    head = fl_b.clean(head.get_text(" ")) if head else ""
    st = d.find("strong")
    name = fl_b.clean(st.get_text(" ")) if st else ""
    first_p = d.find("p")
    name_all = [fl_b.clean(x) for x in first_p.get_text("\n").split("\n") if fl_b.clean(x)] if first_p else []
    ad = d.find("address")
    al = [fl_b.clean(x) for x in ad.get_text("\n").split("<br/>")] if ad else []
    al = []
    if ad:
        for br in ad.find_all("br"):
            br.replace_with("|")
        al = [fl_b.clean(x) for x in ad.get_text(" ").split("|") if fl_b.clean(x)]
    street = postcode = town = country = ""
    extra = {"list_heading": head}
    for i, ln in enumerate(al):
        m = re.match(r"^(?:([A-Z]{1,3})\s*-\s*)?(\d{4,5})\s+(.+)$", ln)
        if m:
            postcode, town = m.group(2), m.group(3)
            street = " ".join(al[:i])
            rest = al[i + 1:]
            country = "DE" if len(postcode) == 5 and not m.group(1) and not rest else (m.group(1) or "")
            if rest:
                extra["address_rest"] = " | ".join(rest)
            break
    else:
        extra["address_as_shown"] = " | ".join(al)
    if len(name_all) > 1 or (name_all and name_all[0] != name):
        extra["name_lines"] = name_all
    web = ""
    for a in d.find_all("a", href=True):
        if a["href"].startswith("http"):
            web = a["href"].strip()
            break
    CC = {"Deutschland": "DE", "Österreich": "AT", "Schweiz": "CH", "Italien": "IT", "Luxemburg": "LU",
          "Finnland": "FI", "Israel": "IL", "Georgia": "GE", "Australien": "AU", "Libanon": "LB", "Portugal": "PT"}
    shown = town or extra.get("address_as_shown", "")
    mc = re.search(r",\s*([A-Za-zÄÖÜäöü]+)$", shown)
    if mc and mc.group(1) in CC:
        country = CC[mc.group(1)]
        if town:
            town = town[:mc.start()].strip()
    rows.append({"membership_type": head.replace("Mitglieder", "Mitglied").replace("liche ", "liches "),
                 "member_name": name or (name_all[0] if name_all else ""), "street": street, "postcode": postcode,
                 "town": town, "country": country, "website": web, "source_url": URL, "extra": extra})
fl_b.write("zement", rows)
import collections
print(collections.Counter(r["extra"]["list_heading"] for r in rows))
for r in rows:
    print(r["member_name"], "|", r["street"], "|", r["postcode"], r["town"], r["country"], "|", r["website"], "|", {k: v for k, v in r["extra"].items() if k != "list_heading"})
txt = s.get_text(" ", strip=True)
for m in re.finditer(r"[^.]{0,100}\b\d{2,3}\s+(?:Mitglied|Unternehmen|Zementwerke)[^.]{0,80}", txt):
    print("stated:", m.group(0))
