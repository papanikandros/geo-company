"""IK Industrievereinigung Kunststoffverpackungen — member list (A–Z toggles on one page)."""
import re

from bs4 import BeautifulSoup

import fl_b

URL = "https://kunststoffverpackungen.de/der-verband/mitgliedschaft/"
s = BeautifulSoup(fl_b.fetch("ik", URL), "lxml")
rows, seen_titles = [], []
for tg in s.select("div.toggle"):
    title = fl_b.clean(tg.select_one(".toggle-title").get_text(" "))
    if not re.fullmatch(r"[A-ZÄÖÜ]|[0-9#–-]+|[A-Z]\s*[-–/]\s*[A-Z]", title):
        print("skipped toggle:", title[:80])
        continue
    seen_titles.append(title)
    for li in tg.select("li"):
        if li.find("li"):
            continue
        name = fl_b.clean(li.get_text(" "))
        if not name:
            continue
        a = li.find("a", href=True)
        extra = {"letter": title}
        m = re.search(r"https?://[\w./-]+", name)
        if m:
            extra["name_as_shown"] = name
            name = fl_b.clean(name.replace(m.group(0), ""))
        rows.append({"member_name": name, "website": a["href"].strip() if a else "",
                     "source_url": URL, "extra": extra})
print("letters:", " ".join(seen_titles))
fl_b.write("ik", rows)
txt = s.get_text(" ", strip=True)
for m in re.finditer(r"[^.]{0,80}\b\d{2,4}\s+Mitglied[^.]{0,60}", txt):
    print("stated:", m.group(0))
