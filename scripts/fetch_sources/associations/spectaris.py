"""SPECTARIS members: one list page + a profile page per member that has one."""
import re
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import fetchlib4 as F
from bs4 import BeautifulSoup

ROOT = "https://www.spectaris.de"
LIST = ROOT + "/verband/mitglieder"


def txt(el):
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip() if el else ""


soup = BeautifulSoup(F.fetch("spectaris", LIST, "start.html", delay=1.5), "lxml")
entries = soup.select("div.address-list-entry")
print("entries", len(entries))
rows = []
nprof = failed = 0
for e in entries:
    name = txt(e.select_one(".member-name .align-middle"))
    city = txt(e.select_one(".member-address-city"))
    street = txt(e.select_one(".member-address-street"))
    m = re.match(r"^([A-Z]{1,2}-)?(\d{4,5})\s+(.+)$", city)
    postcode, town = (m.group(2), m.group(3)) if m else ("", city)
    web = e.select_one(".member-contact-web a[href]")
    prof = e.select_one(".member-name a[href]") or e.select_one(".member-profile-link a[href]")
    row = {"member_name": name, "street": street, "postcode": postcode, "town": town,
           "website": web["href"].strip() if web else "", "source_url": LIST, "extra": {}}
    if prof and prof["href"].startswith("/verband/mitglieder/adresse/"):
        purl = ROOT + prof["href"]
        slug = prof["href"].rstrip("/").rsplit("/", 1)[-1]
        slug = re.sub(r"[^A-Za-z0-9_.-]", "_", slug)
        row["profile_url"] = purl
        t = F.fetch("spectaris", purl, f"profile_{slug}.html", delay=1.2)
        if t is None:
            failed += 1
        else:
            nprof += 1
            ps = BeautifulSoup(t, "lxml").select_one("div.address-single")
            if ps:
                cats = []
                for a in ps.select(".address-list-category a"):
                    c = txt(a)
                    if c and c not in cats:
                        cats.append(c)
                row["category"] = " | ".join(cats)
                # address block: name / street / postcode town / country
                for p in ps.select("div.row div.row p"):
                    lines = [re.sub(r"\s+", " ", x).strip() for x in p.get_text("\n").split("\n")]
                    lines = [x for x in lines if x]
                    if len(lines) >= 3 and any(re.search(r"\d{4,5}", x) for x in lines):
                        last = lines[-1]
                        if not re.search(r"\d", last) and len(last) < 40 and last != row["town"]:
                            row["country"] = last
                        if not row["postcode"]:
                            for i, x in enumerate(lines):
                                if re.fullmatch(r"\d{4,5}", x) and i + 1 < len(lines):
                                    row["postcode"], row["town"] = x, lines[i + 1]
                        break
                wrap = ps.select_one(".address-text-wrap")
                if wrap:
                    for x in wrap.select(".address-list-category, h2"):
                        x.extract()
                    d = txt(wrap)
                    d = re.sub(r"^Produktgruppen\s*", "", d)
                    d = re.sub(r"^Selbstdarstellung des Unternehmens\s*", "", d)
                    if d:
                        row["extra"]["description"] = d[:800]
                if not row["website"]:
                    w = ps.select_one("ul.linklist a[href]")
                    if w:
                        row["website"] = w["href"].strip()
    rows.append(row)
print("profiles read", nprof, "failed", failed)
F.write_members("spectaris", rows)
