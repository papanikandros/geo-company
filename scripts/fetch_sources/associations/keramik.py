"""Ceramic associations (keramverbaende.de): member lists of VKI (four sections), AGV (tiles), FSKI (sanitary ware)."""
import collections
import re

from bs4 import BeautifulSoup

import fl_b

B = "https://www.keramverbaende.de/content/de/"
PAGES = [
    ("vki/mitglieder/geschirr/geschirr.php", "Verband der Keramischen Industrie (VKI)", "Geschirr"),
    ("vki/mitglieder/technische_keramik/technische_keramik.php", "Verband der Keramischen Industrie (VKI)", "Technische Keramik"),
    ("vki/mitglieder/ofenkachel/ofenkachel.php", "Verband der Keramischen Industrie (VKI)", "Ofenkachel"),
    ("vki/mitglieder/weitere_mitglieder/weitere_mitglieder.php", "Verband der Keramischen Industrie (VKI)", "Weitere Mitglieder"),
    ("agv/mitglieder/gesamtmitglieder/gesamtmitglieder.php", "Arbeitgeberverband der Keramischen Fliesenindustrie (AGV)", "Fliesen"),
    ("fski/mitglieder/gesamtmitglieder/gesamtmitglieder.php", "Fachverband Sanitär-Keramische Industrie (FSKI)", "Sanitärkeramik"),
    ("bvki/mitglieder/gesamtmitglieder/gesamtmitglieder.php", "Bundesverband Keramische Industrie (BVKI)", ""),
]
CC = {"Germany": "DE", "Deutschland": "DE", "Austria": "AT", "Österreich": "AT", "Switzerland": "CH", "Schweiz": "CH",
      "Czech Republic": "CZ", "Italy": "IT", "France": "FR", "Netherlands": "NL", "Luxembourg": "LU"}
SITE = re.compile(r"^(Werk|Kachelwerk|Standort|Betrieb|Niederlassung|\(Zentrale\)|Zentrale|Unternehmensb)")
rows = []
for path, assoc, cat in PAGES:
    url = B + path
    s = BeautifulSoup(fl_b.fetch("keramik", url), "lxml")
    main = s.select_one("div.main-container") or s
    webs = {}
    lines = [fl_b.clean(x) for x in main.get_text("\n", strip=True).split("\n") if fl_b.clean(x)]
    # link targets, keyed by the text shown
    for a in main.find_all("a", href=True):
        if a["href"].startswith("http"):
            webs[fl_b.clean(a.get_text(" "))] = a["href"].strip()
    entries, cur, expect = [], None, 1
    for ln in lines:
        if ln == f"{expect}.":
            cur = []
            entries.append(cur)
            expect += 1
            continue
        if ln in ("Rechtliches", "Impressum"):
            cur = None
        if cur is not None:
            cur.append(ln)
    print(path, "entries", len(entries))
    if assoc.endswith("(BVKI)"):
        print("  BVKI members are associations, not companies — left out:", [e[0] for e in entries])
        continue
    for e in entries:
        pi = next((i for i, ln in enumerate(e) if re.match(r"^\d{4,5}\s+\S", ln)), None)
        extra = {"member_of": assoc}
        if pi is None:
            extra["lines_as_shown"] = e
            rows.append({"member_name": e[0], "category": cat, "source_url": url, "extra": extra})
            continue
        m = re.match(r"^(\d{4,5})\s+(.+)$", e[pi])
        head = e[:pi]
        street = head[-1] if len(head) > 1 else ""
        names = head[:-1] if len(head) > 1 else head
        country = ""
        if pi + 1 < len(e) and e[pi + 1] in CC:
            country = CC[e[pi + 1]]
        elif pi + 1 < len(e) and not re.match(r"^(Tel|Fax|E-Mail|Web)", e[pi + 1]):
            extra["country_as_shown"] = e[pi + 1]
        web = ""
        if "Web:" in e:
            shown = e[e.index("Web:") + 1] if e.index("Web:") + 1 < len(e) else ""
            web = webs.get(shown, "") or (("http://" + shown) if shown else "")
        site = ""
        if len(names) > 1:
            second = " ".join(names[1:])
            if SITE.match(second) or second.startswith(("Plant ", "Zweigniederlassung")):
                site = second
            elif not re.search(r"\b(GmbH|AG|KG|e\.K\.|SE)", names[0]) and re.search(r"\b(GmbH|AG|KG)\b", second):
                names[0] = names[0] + " " + second
            else:
                extra["name_line_2"] = second
        if street.startswith("Postfach"):
            extra["address_is_po_box"] = True
        rows.append({"member_name": names[0], "site_name": site, "street": street, "postcode": m.group(1),
                     "town": m.group(2), "country": country, "website": web, "category": cat,
                     "source_url": url, "extra": extra})
fl_b.write("keramik", rows)
print(collections.Counter(r["category"] for r in rows))
print("distinct names:", len({r["member_name"] for r in rows}))
for r in rows:
    if r.get("site_name") or len(r["extra"]) > 1 or not r.get("website") or r.get("country") != "DE":
        print("check:", r["member_name"], "|", r.get("site_name"), "|", r.get("street"), "|", r.get("postcode"), r.get("town"), r.get("country"), "|", r.get("website"), "|", {k: v for k, v in r["extra"].items() if k != "member_of"})
