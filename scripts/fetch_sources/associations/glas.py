"""Bundesverband Glasindustrie — members per section (Fachgruppe), one page, entries per plant."""
import re
import sys

from bs4 import BeautifulSoup

import fl_b

URL = "https://www.bvglas.de/ueber-den-bv-glas/mitglieder"
DEBUG = len(sys.argv) > 1
s = BeautifulSoup(fl_b.fetch("glas", URL), "lxml")
rows = []
SITE = re.compile(r"^(Werk|Standort|Betrieb|Niederlassung|Zweigniederlassung|Hauptverwaltung|Verwaltung|Glaswerk|Plant)\b")


def lines_of(el):
    for br in el.find_all("br"):
        br.replace_with("\n")
    return [fl_b.clean(x.replace("\xa0", " ")) for x in el.get_text("").split("\n") if fl_b.clean(x.replace("\xa0", " "))]


for btn in s.select("button.klappbox"):
    section = fl_b.clean(btn.get_text(" "))
    box = s.select_one(btn["data-target"])
    cur = None
    for el in box.find_all(["h3", "h4", "p"]):
        if el.find_parent(["h3", "h4", "p"]):
            continue
        if el.name in ("h3", "h4"):
            nl = lines_of(el)
            if not nl:
                continue
            cur = {"member_name": nl[0], "name_lines": nl[1:], "addr": [], "website": "", "section": section, "other": []}
            rows.append(cur)
            continue
        if cur is None:
            if DEBUG and fl_b.clean(el.get_text(" ")):
                print("  text before first entry:", section, "|", fl_b.clean(el.get_text(" "))[:100])
            continue
        for a in el.find_all("a", href=True):
            if a["href"].startswith("http") and not cur["website"]:
                cur["website"] = a["href"].strip()
        pl = lines_of(el)
        if (pl and cur["addr"] and not re.search(r"\d", pl[0]) and re.search(r"\b(GmbH|AG|KG|SE)\b", pl[0])
                and any(re.match(r"^\d{5}\s", x) for x in pl)):
            # an entry written as plain text, without a heading
            cur = {"member_name": pl[0], "name_lines": [], "addr": [], "website": "", "section": section, "other": []}
            rows.append(cur)
            pl = pl[1:]
        for ln in pl:
            if re.match(r"^(Tel|Fax|E-Mail|Telefon|Mobil|Email)\b", ln) or "@" in ln or re.match(r"^(www\.|https?://)", ln):
                continue
            cur["addr"].append(ln)

out = []
for r in rows:
    addr = r["addr"]
    pairs = []
    i = 0
    rest = []
    while i < len(addr):
        m = re.match(r"^(?:([A-Z]{1,3})\s*-\s*)?(\d{4,5})\s+(.+)$", addr[i])
        if m and i > 0 and not re.match(r"^\d{4,5}\s", addr[i - 1]):
            pairs.append((addr[i - 1], m.group(2), m.group(3), m.group(1) or ""))
            if rest and rest[-1] == addr[i - 1]:
                rest.pop()
        elif m:
            pairs.append(("", m.group(2), m.group(3), m.group(1) or ""))
        else:
            rest.append(addr[i])
        i += 1
    street = postcode = town = cc = ""
    extra = {}
    real = [p for p in pairs if not re.match(r"^(Postfach|PF|Postf)\b", p[0])]
    pobox = [p for p in pairs if re.match(r"^(Postfach|PF|Postf)\b", p[0])]
    use = real[0] if real else (pobox[0] if pobox else None)
    if use:
        street, postcode, town, cc = use
    if pobox and real:
        extra["po_box"] = f"{pobox[0][0]}, {pobox[0][1]} {pobox[0][2]}"
    if len(real) > 1:
        extra["further_addresses"] = [f"{p[0]}, {p[1]} {p[2]}" for p in real[1:]]
    if rest:
        extra["other_lines"] = rest
    site = ""
    nl = r["name_lines"]
    name = r["member_name"]
    if SITE.match(name) and out:
        # heading is only a plant name: it belongs to the company entry before it
        site, name = name, out[-1]["member_name"]
        extra["company_from"] = "entry before it on the page"
    if nl:
        if SITE.match(nl[-1]):
            site = nl[-1]
            nl = nl[:-1]
        if nl and (not re.search(r"\b(GmbH|AG|KG|SE)\b", name) or nl[0][:1].islower()):
            name = name + " " + " ".join(nl)
        elif nl:
            extra["name_line_2"] = " | ".join(nl)
    cc = {"D": "DE", "A": "AT"}.get(cc, cc)
    out.append({"member_name": name, "site_name": site, "street": street, "postcode": postcode,
                "town": town, "country": "DE" if len(postcode) == 5 and not cc else cc,
                "membership_type": "Fördermitglied" if "Förder" in r["section"] else "Mitglied",
                "website": r["website"], "category": r["section"], "source_url": URL, "extra": extra})
# a plant entry without a link of its own: take the link shown at the same company in the same section
for r in out:
    if not r["website"]:
        don = {o["website"].rstrip("/") for o in out if o["website"] and
               (o["member_name"].startswith(r["member_name"]) or r["member_name"].startswith(o["member_name"]))}
        if len(don) == 1:
            r["website"] = don.pop()
            r["extra"]["website_from"] = "entry of the same company on the page"
fl_b.write("glas", out)
print("distinct names:", len({r["member_name"] for r in out}))
import collections
print(collections.Counter(r["category"] for r in out))
if DEBUG:
    for r in out:
        print(r["member_name"], "|", r["site_name"], "|", r["street"], "|", r["postcode"], r["town"], r["country"], "|", r["website"], "|", r["extra"])
