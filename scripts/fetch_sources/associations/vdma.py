"""VDMA members: the public page request behind the member search, empty query.

usage: vdma.py probe   -> fetch pages 0,1,2 only and show the structure
       vdma.py         -> all pages, write members.csv
"""
import json
import re
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import fetchlib4 as F

P = "_org_vdma_publicusers_portlet_PublicUsersPortlet_INSTANCE_H0VO3QljCiRM_"
URL = ("https://www.vdma.eu/de/mitglieder?p_p_id=org_vdma_publicusers_portlet_PublicUsersPortlet"
       "_INSTANCE_H0VO3QljCiRM&p_p_lifecycle=2&p_p_state=normal&p_p_mode=view"
       "&p_p_resource_id=getPage&p_p_cacheability=cacheLevelPage")
PAGE_URL = "https://www.vdma.eu/de/mitglieder"


def page(n):
    url = f"{URL}&{P}query=&{P}s=&{P}page={n}"
    t = F.fetch("vdma", url, f"page_{n:04d}.json", delay=1.1)
    if t is None:
        return None
    d = json.loads(t)
    pl = d.get("publicUserList")
    return json.loads(pl) if isinstance(pl, str) else pl


def clean(v):
    return re.sub(r"\s+", " ", str(v)).strip() if v not in (None, "null") else ""


if len(sys.argv) > 1 and sys.argv[1] == "probe":
    for n in (0, 1, 2):
        d = page(n)
        if d is None:
            print(n, "FAILED")
            continue
        print(n, {k: v for k, v in d.items() if k != "content"})
        c = d.get("content") or []
        print(" items", len(c), [x.get("companyName") for x in c][:10])
        if n == 0 and c:
            print(json.dumps(c[0], ensure_ascii=False, indent=1)[:3000])
    sys.exit(0)

first = page(1)
total_pages = int(first["totalPages"])
print("totalPages", total_pages, {k: v for k, v in first.items() if k != "content"})
START = 1
items = {}
order = []
failed = []
for n in range(START, total_pages + 1):
    d = page(n)
    if d is None:
        failed.append(n)
        if len(failed) > 5:
            print("too many failures, stopping at", n)
            break
        continue
    for m in d.get("content") or []:
        k = m.get("id") or (m.get("companyName"), m.get("zip"))
        if k not in items:
            items[k] = m
            order.append(k)
print("failed pages", failed, "distinct members", len(items))

KNOWN = {"id", "companyName", "address", "plz", "city", "country", "webAddr", "email",
         "phoneNum", "faxNum", "personName", "logoUrl"}
rows = []
for k in order:
    m = items[k]
    g = lambda *names: next((clean(m[x]) for x in names if m.get(x) not in (None, "", "null")), "")
    extra = {"vdma_id": m.get("id")}
    for kk, v in m.items():
        if kk not in KNOWN and v not in (None, "", [], {}, "null"):
            extra[kk] = v
    rows.append({
        "member_name": g("companyName"),
        "street": g("address"),
        "postcode": g("plz"),
        "town": g("city"),
        "country": g("country"),
        "website": g("webAddr"),
        "source_url": PAGE_URL,
        "extra": extra,
    })
F.write_members("vdma", rows)
