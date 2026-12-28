"""VDA members: one page per member group, list embedded in the page data.

usage: vda.py show  -> print the first items of each list
       vda.py       -> write members.csv
"""
import json
import re
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import fetchlib4 as F

GROUPS = [
    ("herstellergruppe-i", "Herstellergruppe I"),
    ("herstellergruppe-ii", "Herstellergruppe II"),
    ("herstellergruppe-iii", "Herstellergruppe III"),
    ("ausserordentliche-mitglieder", "Außerordentliche Mitglieder"),
    ("koerperschaftliche-mitglieder", "Körperschaftliche Mitglieder"),
    ("start-ups", "Startups"),
]
show = len(sys.argv) > 1 and sys.argv[1] == "show"
rows = []
for slug, label in GROUPS:
    url = "https://www.vda.de/vda/de/mitglieder/unsere-mitglieder/" + slug
    t = F.fetch("vda", url, "unsere-mitglieder__" + slug + ".html", delay=1.5)
    if t is None:
        print("FAILED", slug)
        continue
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', t, re.S)
    pj = json.loads(m.group(1))["props"]["pageProps"]["pageJson"]
    main = pj.get("main", {})
    headline = ""
    n = 0
    for k in main.get("@nodes", []):
        c = main[k]
        tpl = c.get("mgnl:template", "")
        if tpl.endswith("contentStage"):
            headline = re.sub(r"<[^>]+>", " ", c.get("text") or c.get("headline") or "")
            headline = re.sub(r"\s+", " ", headline).strip()
        if show and not tpl.endswith("contentMembersList"):
            if tpl.endswith(("RichText", "HeadlineText", "contentStage")):
                print("  text:", json.dumps({kk: v for kk, v in c.items() if kk in ("richtext", "headline", "text", "subline")}, ensure_ascii=False)[:1500])
            continue
        if not tpl.endswith("contentMembersList"):
            continue
        items = c.get("items")
        if show:
            print("=====", slug, "category:", json.dumps(c.get("category"), ensure_ascii=False)[:300],
                  "items type", type(items).__name__, len(items))
            sample = items[:3] if isinstance(items, list) else list(items.items())[:8]
            print(json.dumps(sample, ensure_ascii=False, indent=1)[:2500])
            keys = {}
            for it in (items if isinstance(items, list) else []):
                if isinstance(it, dict):
                    for kk, v in it.items():
                        if v not in (None, "", [], {}):
                            keys[kk] = keys.get(kk, 0) + 1
            print("keys", keys)
            continue
        for it in items:
            name = it if isinstance(it, str) else (it.get("company") or "")
            extra = {}
            if isinstance(it, dict):
                extra = {kk: v for kk, v in it.items()
                         if not kk.startswith("@") and kk not in ("company", "homepage", "group")
                         and v not in (None, "", [], {})}
            web = "" if isinstance(it, str) else (it.get("homepage") or "")
            if isinstance(web, dict):
                web = web.get("href") or web.get("link") or ""
            rows.append({
                "member_name": re.sub(r"\s+", " ", name).strip(),
                "website": web,
                "category": (it.get("group") if isinstance(it, dict) else "") or label,
                "membership_type": label,
                "source_url": url,
                "extra": extra,
            })
            n += 1
    print(slug, n, "|", headline[:200])
if not show:
    F.write_members("vda", rows)
