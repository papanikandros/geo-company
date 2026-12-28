"""Bundesverband der Deutschen Kalkindustrie — member list (paged, 12 per page)."""
import html
import re

from bs4 import BeautifulSoup

import fl_b

BASE = "https://www.kalk.de"
URL = BASE + "/verband/verbandsmitglieder"
todo, done, rows = [URL], set(), []
pageno = {URL: 0}
while todo:
    u = todo.pop(0)
    if u in done:
        continue
    done.add(u)
    if len(done) > 40:
        raise SystemExit("too many pages")
    t = fl_b.fetch("kalk", u)
    for m in re.finditer(r'href="([^"]*pageNumber%5D=(\d+)[^"]*)"', t):
        link = BASE + html.unescape(m.group(1))
        if link not in done and link not in todo:
            todo.append(link)
            pageno[link] = int(m.group(2))
    s = BeautifulSoup(t, "lxml")
    n = 0
    for h in s.select("h3.mb-6"):
        box = h.parent
        name = fl_b.clean(h.get_text(" "))
        ps = box.find_all("p")
        addr = [fl_b.clean(p.get_text(" ")) for p in ps if "mb-0" in p.get("class", [])]
        sub = [fl_b.clean(p.get_text(" ")) for p in ps if not p.get("class")]
        a = box.find("a", href=True)
        street = postcode = town = country = ""
        extra = {"list_page": pageno[u]}
        for i, ln in enumerate(addr):
            m = re.match(r"^(?:([A-Z]{1,3})-)?(\d{4,5})\s+(.+)$", ln)
            if m:
                postcode, town = m.group(2), m.group(3)
                country = "DE" if len(postcode) == 5 and not m.group(1) else (m.group(1) or "")
                street = " ".join(addr[:i])
                break
        else:
            extra["address_as_shown"] = " | ".join(addr)
        if sub:
            extra["name_addition"] = " | ".join(x for x in sub if x)
        rows.append({"member_name": name, "street": street, "postcode": postcode, "town": town,
                     "country": country, "website": a["href"].strip() if a else "",
                     "source_url": u, "extra": extra})
        n += 1
    print("page", pageno[u], "entries", n)
# the same entry can show on two pages if the paging overlaps
seen, out = set(), []
for r in rows:
    k = (r["member_name"], r["street"], r["postcode"], r["extra"].get("name_addition", ""))
    add = r["extra"].get("name_addition", "")
    if re.search(r"\b(Werk|Kalkwerk|Betriebsstätte)\b", add):
        r["site_name"] = add
    if not r["country"]:
        tld = re.sub(r"/.*$", "", re.sub(r"^https?://", "", r["website"])).rsplit(".", 1)[-1]
        r["country"] = {"at": "AT", "ch": "CH"}.get(tld, "")
    if r["extra"]["list_page"] == 0:
        r["extra"]["list_page"] = 1
    if k in seen:
        print("duplicate dropped:", k)
        continue
    seen.add(k)
    out.append(r)
fl_b.write("kalk", out)
print("distinct names:", len({r["member_name"] for r in out}))
for r in out:
    if r["country"] != "DE" or not r["website"] or len(r["extra"]) > 1:
        print("check:", r["member_name"], "|", r["street"], "|", r["postcode"], r["town"], r["country"], "|", r["website"], r["extra"])
