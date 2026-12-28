"""BSW Solar (German solar industry association) members: 100 list pages (10 each) + one profile page per member."""
import re
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from bs4 import BeautifulSoup

from fetchlib_e import Fetcher, clean, write_members

LIST = "https://www.solarwirtschaft.de/unsere-mitglieder/mitgliedersuche/"
f = Fetcher("bsw", delay=1.0)
LIMIT = int(sys.argv[1]) if len(sys.argv) > 1 else 10 ** 6
COUNTRY = {"deutschland": "DE", "germany": "DE", "österreich": "AT", "austria": "AT",
           "schweiz": "CH", "switzerland": "CH", "niederlande": "NL", "netherlands": "NL",
           "belgien": "BE", "belgium": "BE", "frankreich": "FR", "france": "FR", "china": "CN",
           "italien": "IT", "italy": "IT", "spanien": "ES", "spain": "ES", "polen": "PL",
           "dänemark": "DK", "denmark": "DK", "luxemburg": "LU", "usa": "US"}

first = f.get(LIST, name="list_001.html")
m = re.search(r'data-found-posts="(\d+)"', first)
found = int(m.group(1)) if m else 0
last = max(int(x) for x in re.findall(r"mitgliedersuche/page/(\d+)/", first))
print("stated members:", found, "list pages:", last)

# labels of the filter terms, where the page carries them as options
labels = {}
for val, txt in re.findall(r'<option[^>]*value="([^"]+)"[^>]*>([^<]+)</option>', first):
    labels[val] = clean(txt)

members = []
seen = set()
for p in range(1, last + 1):
    if p > LIMIT:
        break
    url = LIST if p == 1 else LIST + "page/%d/" % p
    t = f.get(url, name="list_%03d.html" % p)
    if t is None:
        print("FAILED list page", p)
        continue
    s = BeautifulSoup(t, "lxml")
    n = 0
    for art in s.select('article[id^="member-"]'):
        pid = art["id"].split("-")[1]
        if pid in seen:
            continue
        seen.add(pid)
        h = art.find(class_="article__headline")
        a = art.find("a", class_="article__link", href=True)
        tax = {}
        for c in art.get("class", []):
            mm = re.match(r"member_(type|sector|product|service)-(.+)$", c)
            if mm:
                tax.setdefault(mm.group(1), []).append(mm.group(2))
        body = art.find(class_="article__body")
        lines = [clean(x) for x in body.get_text("\n").split("\n") if clean(x)] if body else []
        members.append({"pid": pid, "name": clean(h.get_text(" ")) if h else "",
                        "profile": a["href"] if a else "", "tax": tax, "lines": lines,
                        "src": url})
        n += 1
    if n != 10:
        print("  list page %d: %d new members" % (p, n))
print("members on list pages:", len(members))

rows = []
noprofile = 0
for i, mb in enumerate(members):
    street = postcode = town = country_raw = site = ""
    t = f.get(mb["profile"]) if mb["profile"] else None
    if t:
        s = BeautifulSoup(t, "lxml")
        art = s.find("article", class_="item--member")
        if art:
            def li(kind):
                x = art.find("li", class_="type--" + kind)
                return clean(x.get_text(" ")) if x else ""
            street, postcode, town, country_raw = li("streetname"), li("zipcode"), li("city"), li("country")
            foot = art.find("footer", class_="item__footer")
            if foot:
                a = foot.find("a", href=True)
                if a and a["href"].startswith("http"):
                    site = clean(a["href"])
                    site = re.sub(r"^(https?://)\s+", r"\1", site)      # "https:// host"
                    site = re.split(r"[;,\s]", site)[0]                  # first of several
                    if re.match(r"^https?:/*$", site):                   # bare scheme = none
                        site = ""
    else:
        noprofile += 1
    if not (street or postcode or town) and mb["lines"]:
        ls = mb["lines"]
        street = ls[0] if len(ls) > 1 else ""
        for x in ls:
            mm = re.match(r"^(\d{4,5})\s+(.+)$", x)
            if mm:
                postcode, town = mm.group(1), mm.group(2)
        if ls and not re.search(r"\d", ls[-1]):
            country_raw = ls[-1]
    cats = []
    for kind in ("type", "sector", "product", "service"):
        for slug in mb["tax"].get(kind, []):
            cats.append("%s: %s" % (kind, labels.get(slug, slug)))
    rows.append({"member_name": mb["name"], "street": street, "postcode": postcode, "town": town,
                 "country": COUNTRY.get(country_raw.lower(), country_raw), "website": site,
                 "category": " | ".join(cats), "profile_url": mb["profile"], "source_url": mb["src"],
                 "extra": {"post_id": mb["pid"], "address_on_list": " | ".join(mb["lines"])}})
    if (i + 1) % 100 == 0:
        print("  profiles done:", i + 1, flush=True)
print("profiles missing:", noprofile)
write_members("bsw", rows)
f.summary()
