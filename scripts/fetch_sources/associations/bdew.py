"""BDEW (energy and water industry association) member overview: one page per letter."""
import html
import re
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from bs4 import BeautifulSoup

from fetchlib_e import Fetcher, clean, write_members

START = "https://www.bdew.de/verband/mitglieder/mitgliederuebersicht/"
f = Fetcher("bdew", delay=2.0)
first = f.get(START)
letters = []
for h in re.findall(r'href="(/verband/mitglieder/mitgliederuebersicht/\?letter=[^"]+)"', first):
    u = "https://www.bdew.de" + html.unescape(h)
    if u not in letters:
        letters.append(u)
print("letter pages:", len(letters))

STATES = {"Baden-Württemberg", "Bayern", "Berlin", "Brandenburg", "Bremen", "Hamburg", "Hessen",
          "Mecklenburg-Vorpommern", "Niedersachsen", "Nordrhein-Westfalen", "Rheinland-Pfalz",
          "Saarland", "Sachsen", "Sachsen-Anhalt", "Schleswig-Holstein", "Thüringen"}


def parse(text, src):
    s = BeautifulSoup(text, "lxml")
    out = []
    for li in s.select("li.bdew__memberlist__item"):
        a = li.select_one(".bdew__memberlist__link")
        cols = li.select("div.row > div")
        name = clean(a.get_text(" ")) if a else clean(cols[0].get_text(" ")) if cols else ""
        site = a.get("href", "") if a and a.name == "a" else ""
        if site and not site.startswith("http"):
            site = ""
        city = li.select_one(".bdew__memberlist__city")
        reg = li.select_one(".bdew__memberlist__region")
        region = clean(reg.get_text(" ")) if reg else ""
        head = li.find_previous("h2", class_="bdew__memberlist__title")
        row = {"member_name": name, "town": clean(city.get_text(" ")) if city else "",
               "website": site, "source_url": src,
               "extra": {"list_letter": clean(head.get_text()) if head else ""}}
        if region in STATES:
            row["state"] = region
            row["country"] = "DE"
        elif region:
            row["extra"]["region_as_shown"] = region
        out.append(row)
    return out


pages = [(START, first)]
for u in letters:
    t = f.get(u)
    if t is None:
        print("FAILED", u)
        continue
    pages.append((u, t))
rows = []
seen = set()
for u, t in pages:
    got = parse(t, u)
    new = 0
    for r in got:
        k = (r["member_name"], r["town"], r["website"])
        if k in seen:
            continue
        seen.add(k)
        rows.append(r)
        new += 1
    print("  %-75s %4d entries, %4d new" % (u[-40:], len(got), new))
m = re.search(r"([\d.]+)\s+Mitglied", BeautifulSoup(first, "lxml").get_text(" "))
print("count text on page:", m.group(0) if m else "none found")
write_members("bdew", rows)
f.summary()
