"""BDG "Wer gießt was?" foundry directory — the page's own search, sent once per federal state.

The search form has a state selector without an empty choice; a search without a state
answers with nothing. No Excel export is offered (it is switched off in the page script).
Contact persons, phone numbers and e-mail addresses are not stored.
"""
import collections
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

import fl_b

START = "https://wer-giesst-was.de/"
MATERIALS = ["Gusseisen mit Lamellengraphit", "Gusseisen mit Kugelgraphit / Temperguss", "Stahlguss",
             "Aluminiumguss", "Kupferguss", "Spezielle NE-Legierungen"]
start = BeautifulSoup(fl_b.fetch("guss", START), "lxml")
form = start.find("form", id="searchWGW")
action = urljoin(START, form["action"])
zones = [(o.get("value"), o.get_text(strip=True)) for o in
         form.find("select", attrs={"name": re.compile("companyzone")}).find_all("option")]


def form_data(zone):
    data = []
    for el in form.find_all(["input", "select"]):
        n = el.get("name")
        if not n:
            continue
        if el.name == "select":
            data.append((n, zone))
        elif el.get("type") in ("hidden", "text"):
            data.append((n, el.get("value") or ""))
        elif el.get("type") == "radio" and el.has_attr("checked"):
            data.append((n, el.get("value")))
    return data


rows, seen = [], set()
for zid, zname in zones:
    t = fl_b.fetch("guss", action, data=form_data(zid), headers={"X-Requested-With": "XMLHttpRequest", "Referer": START})
    s = BeautifulSoup(t, "lxml")
    tb = s.find("table", id="wgw-resulttable")
    trs = tb.select("tbody tr") if tb else []
    print(f"{zname}: {len(trs)} entries, {len(t) / 1e6:.2f} MB")
    for tr in trs:
        td = tr.find_all("td")
        name, plz, town, state = [fl_b.clean(x.get_text(" ")) for x in td[:4]]
        a = td[5].find("a", href=True)
        ml = td[6].find("a", href=True)
        mid = ml["href"].lstrip("#") if ml else ""
        cid = mid.replace("bs-modal-", "")
        if cid in seen:
            print("  listed again:", name)
            continue
        seen.add(cid)
        box = s.find(id=mid) if mid else None
        street = ""
        extra = {"directory_id": cid}
        feats = collections.OrderedDict()
        profile = ""
        if box:
            pl = box.select_one("div.print-section-modal a[href]")
            profile = urljoin(START, pl["href"]) if pl else ""
            p = box.find("strong").find_parent("p")
            for br in p.find_all("br"):
                br.replace_with("\n")
            lines = [fl_b.clean(x) for x in p.get_text("").split("\n")]
            lines = [x for x in lines if x and x != ":"]
            # lines: name, [": <PO box no.>", "<postcode> <town>"], street, "<postcode> <town>"
            pairs = [i for i, ln in enumerate(lines) if re.match(r"^\d{4,5}\s+\S", ln)]
            for i in pairs:
                prev = lines[i - 1] if i > 0 else ""
                if prev.startswith(":"):
                    extra["po_box"] = f"{prev.lstrip(': ')}, {lines[i]}"
                elif i > 1 or (i == 1 and prev != name):
                    street = prev if prev != lines[0] else ""
                    if not lines[i].startswith(plz):
                        extra["address_postcode_town"] = lines[i]
            if len(lines) and lines[0] != name:
                extra["name_in_detail"] = lines[0]
            for pp in box.select("div.col-sm-6")[0].find_all("p"):
                tx = fl_b.clean(pp.get_text(" "))
                m = re.search(r"\b(\d{2}\.\d{2}\.\d{4})\b", tx)
                if m and "+" not in tx:
                    extra["founded"] = m.group(1)
            for g in box.select("div.company-featuregroup"):
                gn = fl_b.clean(g.find("strong").get_text(" ")) if g.find("strong") else ""
                items = [fl_b.clean(li.get_text(" ")) for li in g.select("li.feature-item")]
                if gn and items:
                    feats[gn] = items
        mats = [g for g in MATERIALS if g in feats]
        proc = feats.get("Form- und Gießverfahren", [])
        extra["features"] = dict(feats)
        rows.append({"member_name": name, "street": street, "postcode": plz, "town": town, "state": state or zname,
                     "country": "DE", "website": a["href"].strip() if a and a["href"].startswith("http") else "",
                     "category": " | ".join(mats + proc), "profile_url": profile, "source_url": START, "extra": extra})
fl_b.write("guss", rows)
print("distinct names:", len({r["member_name"] for r in rows}))
print("material groups:", collections.Counter(g for r in rows for g in MATERIALS if g in r["extra"]["features"]))
for r in rows[:6]:
    print(r["member_name"], "|", r["street"], "|", r["postcode"], r["town"], "|", r["state"], "|", r["website"], "|", r["category"][:150], "|", {k: v for k, v in r["extra"].items() if k != "features"})
for r in rows:
    if not r["street"]:
        print("no street:", r["member_name"], r["postcode"], r["town"])
