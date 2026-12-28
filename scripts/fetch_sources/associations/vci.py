"""VCI member companies: letter pages 0-9, A–Z."""
import re
import sys
import string

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import fetchlib4 as F
from bs4 import BeautifulSoup

BASE = "https://www.vci.de/der-vci/mitglieder/chemie-unternehmen/seiten.jsp"
rows = []
per = {}
for letter in ["0-9"] + list(string.ascii_uppercase):
    url = f"{BASE}?letter={letter}"
    t = F.fetch("vci", url, f"letter_{letter}.html", delay=2.1)
    if t is None:
        print("FAILED", letter)
        continue
    soup = BeautifulSoup(t, "lxml")
    items = soup.select("li.c-member-companies__list-item")
    per[letter] = len(items)
    for li in items:
        name = li.select_one(".c-member-companies__list-item-label")
        addr = li.select_one(".c-member-companies__list-item-address")
        a = li.select_one("a[href]")
        addr_t = addr.get_text(" ", strip=True).replace("\xa0", " ") if addr else ""
        addr_t = re.sub(r"\s+", " ", addr_t).strip()
        m = re.match(r"^(\S*\d\S*)\s+(.+)$", addr_t)
        postcode, town = (m.group(1), m.group(2)) if m else ("", addr_t)
        others = [p.get_text(" ", strip=True) for p in li.find_all("p")
                  if p is not name and p is not addr and p.get_text(strip=True)]
        rows.append({
            "member_name": name.get_text(" ", strip=True) if name else "",
            "postcode": postcode, "town": town,
            "country": "DE" if re.fullmatch(r"\d{5}", postcode) else "",
            "website": a["href"].strip() if a else "",
            "source_url": url,
            "extra": {"other": others} if others else {},
        })
print(per)
F.write_members("vci", rows)
