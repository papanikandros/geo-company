"""Fetch the VDA member group pages (cached) and show their main components."""
import json
import re
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import fetchlib4 as F

PAGES = ["unsere-mitglieder", "unsere-mitglieder/herstellergruppe-i",
         "unsere-mitglieder/herstellergruppe-ii", "unsere-mitglieder/herstellergruppe-iii",
         "unsere-mitglieder/ausserordentliche-mitglieder",
         "unsere-mitglieder/koerperschaftliche-mitglieder", "unsere-mitglieder/start-ups"]
for p in PAGES:
    url = "https://www.vda.de/vda/de/mitglieder/" + p
    t = F.fetch("vda", url, p.replace("/", "__") + ".html", delay=1.5)
    if t is None:
        print(p, "FAILED")
        continue
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', t, re.S)
    d = json.loads(m.group(1))
    pj = d["props"]["pageProps"]["pageJson"]
    main = pj.get("main", {})
    print("=====", p, len(t), "title:", pj.get("title"))
    for k in main.get("@nodes", []):
        c = main[k]
        s = json.dumps(c, ensure_ascii=False)
        print("  comp", k, c.get("mgnl:template"), len(s), [kk for kk in c if not kk.startswith("@") and kk != "i18n"][:25])
    print("  pageProps keys:", [(k, len(json.dumps(v))) for k, v in d["props"]["pageProps"].items() if k != "pageJson"])
