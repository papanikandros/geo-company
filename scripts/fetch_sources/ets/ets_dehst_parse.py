"""Parse the DEHSt installation list 2025 (word positions from `pdftotext -tsv`) into a CSV.
Usage: ets_dehst_parse.py list.tsv out.csv"""
import sys, csv, re, bisect, collections

tsv, out = sys.argv[1], sys.argv[2]
SRC = "dehst_anlagenliste_2025.pdf"
NUM_RIGHTS = [297.64, 328.82, 362.83, 394.02, 428.03, 460.63, 493.23, 525.83, 559.84, 593.86, 627.87, 659.06,
              693.07, 727.09, 761.10, 795.12, 829.13, 863.15, 894.33, 925.51, 956.69, 987.87, 1019.06, 1050.24]
NUM_COLS = ["emissionen_2005_2007_gesamt_tco2e", "emissionen_2005_2007_schnitt_tco2e",
            "emissionen_2008_2012_gesamt_tco2e", "emissionen_2008_2012_schnitt_tco2e",
            "emissionen_2013_2020_gesamt_tco2e", "emissionen_2013_2020_schnitt_tco2e",
            "emissionen_2020_tco2e", "emissionen_2021_tco2e", "emissionen_2022_tco2e", "emissionen_2023_tco2e",
            "emissionen_2024_tco2e", "vet_2025_tco2e",
            "zuteilung_2005_2007_gesamt_eua", "zuteilung_2005_2007_schnitt_eua",
            "zuteilung_2008_2012_gesamt_eua", "zuteilung_2008_2012_schnitt_eua",
            "zuteilung_2013_2020_gesamt_eua", "zuteilung_2013_2020_schnitt_eua",
            "zuteilung_2020_eua", "zuteilung_2021_eua", "zuteilung_2022_eua", "zuteilung_2023_eua",
            "zuteilung_2024_eua", "zuteilung_2025_eua"]
TEXT_COLS = [("anlagen_id_unionsregister", 0, 44), ("anlagen_nummer_dehst", 44, 76.5), ("betreiber", 76.5, 139.5),
             ("anlagenname", 139.5, 193), ("bundesland", 193, 210), ("plz", 210, 230), ("standort", 230, 270)]
TAIL_COLS = [("kleinemittent_oder_neuer_anwendungsbereich_2024", 1052, 1096), ("taetigkeit_nr", 1096, 1109.5),
             ("haupttaetigkeit_tehg", 1109.5, 99999)]


def column(left, right):
    for name, lo, hi in TEXT_COLS:
        if lo <= left < hi:
            return name
    if left < NUM_RIGHTS[-1] + 1 and left >= 270:
        # numeric block: the column whose right edge is the first >= the word's left edge
        k = bisect.bisect_left(NUM_RIGHTS, left - 0.5)
        return NUM_COLS[min(k, len(NUM_COLS) - 1)]
    for name, lo, hi in TAIL_COLS:
        if lo <= left < hi:
            return name
    return None


def join(words):
    lines = collections.OrderedDict()
    for top, left, t in sorted(words):
        lines.setdefault(round(top, 1), []).append(t)
    s = ""
    for ln in lines.values():
        part = " ".join(ln)
        if s.endswith("\u00ad"):
            s = s[:-1] + part
        elif re.search(r"[a-zäöüß]-$", s) and re.match(r"[a-zäöü]", part) and not re.match(r"(und|oder|bzw)\b", part):
            s = s[:-1] + part
        elif s:
            s = s + " " + part
        else:
            s = part
    return s.replace("\u00ad", "").replace("\ufeff", "").strip()


pages = collections.defaultdict(list)
with open(tsv, encoding="utf-8") as f:
    r = csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
    next(r)
    for x in r:
        if x[0] == "5":
            pages[int(x[1])].append((float(x[7]), float(x[6]), float(x[6]) + float(x[8]), x[11]))

records, problems = [], []
for p in sorted(pages):
    ws = pages[p]
    anchors = sorted(w[0] for w in ws if re.fullmatch(r"\d{5}-\d{4}", w[3]) and 44 <= w[1] < 76)
    if not anchors:
        continue
    for i, a in enumerate(anchors):
        nxt = anchors[i + 1] if i + 1 < len(anchors) else a + 30
        cells = collections.defaultdict(list)
        for top, left, right, t in ws:
            if a - 1 <= top < min(nxt - 1, a + 30) and top < 815:
                c = column(left, right)
                if c:
                    cells[c].append((top, left, t))
        rec = {"page": p}
        for c in [t[0] for t in TEXT_COLS] + NUM_COLS + [t[0] for t in TAIL_COLS]:
            rec[c] = join(cells.get(c, []))
        for c in NUM_COLS:
            v = rec[c]
            rec[c + "_hinweis"] = ""
            if re.fullmatch(r"-?[\d.]+", v):
                rec[c] = v.replace(".", "")
            elif v == "":
                pass
            else:
                rec[c + "_hinweis"] = v
                rec[c] = ""
                if not re.fullmatch(r"keine (Emissionen|Zuteilung)|kein Eintrag", v):
                    problems.append((p, rec["anlagen_nummer_dehst"], c, v))
        for c in ("anlagen_id_unionsregister", "plz", "taetigkeit_nr"):
            if not re.fullmatch(r"\d+", rec[c]):
                problems.append((p, rec["anlagen_nummer_dehst"], c, rec[c]))
        if not rec["betreiber"] or not rec["anlagenname"] or not re.fullmatch(r"[A-Z]{2}", rec["bundesland"]):
            problems.append((p, rec["anlagen_nummer_dehst"], "text", rec["betreiber"] + "|" + rec["anlagenname"] + "|" + rec["bundesland"]))
        records.append(rec)

# collapse the *_hinweis columns into one note column
cols = [t[0] for t in TEXT_COLS] + NUM_COLS + [t[0] for t in TAIL_COLS] + ["hinweis_keine_daten", "page", "source_file"]
with open(out, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for rec in records:
        notes = sorted(set(rec[c + "_hinweis"] for c in NUM_COLS if rec[c + "_hinweis"]))
        rec["hinweis_keine_daten"] = "; ".join(notes)
        rec["source_file"] = SRC
        w.writerow(rec)

print("records", len(records), "distinct ids", len(set(r["anlagen_id_unionsregister"] for r in records)),
      "distinct numbers", len(set(r["anlagen_nummer_dehst"] for r in records)))
print("problems", len(problems))
for pr in problems[:40]:
    print("  ", pr)
tot = sum(int(r["vet_2025_tco2e"]) for r in records if r["vet_2025_tco2e"])
print("sum VET 2025", tot, "rows with VET 2025", sum(1 for r in records if r["vet_2025_tco2e"]))
print("sum Zuteilung 2025", sum(int(r["zuteilung_2025_eua"]) for r in records if r["zuteilung_2025_eua"]))
print("kleinemittent values", collections.Counter(r["kleinemittent_oder_neuer_anwendungsbereich_2024"] for r in records))
print("taetigkeit", collections.Counter((r["taetigkeit_nr"], r["haupttaetigkeit_tehg"]) for r in records).most_common(40))
