"""en2x Wirtschaftsverband Fuels und Energie — member grid (one page)."""
import re

from bs4 import BeautifulSoup

import fl_b

URL = "https://en2x.de/ueber-en2x/mitglieder/"
s = BeautifulSoup(fl_b.fetch("en2x", URL), "lxml")
rows = []
grids = s.select("div.en2x-mitglieder-grid")
print("grids:", len(grids))
for g in grids:
    head = g.find_previous(["h2", "h3", "h4"])
    head = fl_b.clean(head.get_text(" ")) if head else ""
    for it in g.select(".en2x-mitglieder-grid__item"):
        names = [fl_b.clean(x.get_text(" ")) for x in it.select(".en2x-mitglieder-grid__name")]
        if not names:
            names = [it.get("aria-label", "")]
        sub = [fl_b.clean(x.get_text(" ")) for x in it.select(".en2x-mitglieder-grid__overlay > span")
               if "en2x-mitglieder-grid__name" not in x.get("class", [])]
        note = " ".join(x for x in sub if x.startswith("("))
        others = [x for x in sub if not x.startswith("(")]
        if others:
            print("second company on one tile:", names, others)
        names = [n + (" " + note if note else "") for n in names] + others
        sub = others
        for raw in names:
            for nm in [x for x in re.split(r"\s*\n\s*", raw) if x]:
                extra = {"grid_heading": head}
                mt = ""
                m = re.search(r"\(([^)]*)\)\s*$", nm)
                if m:
                    extra["note"] = m.group(1)
                    if "ruht" in m.group(1):
                        mt = "Mitgliedschaft ruht"
                    nm = nm[:m.start()].strip()
                if len(names) > 1 or sub:
                    extra["shown_together"] = it.get("aria-label", "")
                rows.append({"member_name": nm, "website": it.get("href", "") or "",
                             "membership_type": mt, "source_url": URL, "extra": extra})
fl_b.write("en2x", rows)
