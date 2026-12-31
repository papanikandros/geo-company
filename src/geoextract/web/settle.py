"""Stage 3i — settled answers for operators of the energy-plant register that still have no website.

Goal (user decision 2026-12-23): every name ends with an own site, a group site or an explicit
"no website exists". Three routes without a search; all read the register's operator table
(``data/raw/mastr/mastr.db``, table ``market_actors``: seat address, legal form, e-mail), which
the adapter does not carry into the merged table (a row's address is the PLANT, not the seat).

* ``seat`` — the operator has the same seat address (street, number, postcode) as operators
  whose settled websites all lie on one domain, AND the cached imprint of that domain shows this
  street and postcode: ``website_relation = group``, ``website_source = seat_link``. Hand sample
  of 50 links (2026-12-23): with the imprint proof 19 related / 0 unrelated / 4 undecided;
  without it 11 of 22 were unrelated (namesakes on generic domains, shared office buildings).
* ``public`` — towns, districts and municipal associations ("Stadt Sarstedt", "Landkreis
  Passau"): the official website from Wikidata (CC0; ``web/public_sites.parquet``, fetched only
  with ``fetch=True``). The body itself → ``own``; its utility or department → ``group``.
  ``website_verified = wikidata_official``.
* ``absent`` — no website is expected: a private partnership (GbR, eGbR) or sole trader whose
  only contact is a private mailbox, or a private partnership with no e-mail at all, and no row
  of the name has any website: ``website_absent = presumed_private``. An ESTIMATE, not a check:
  hand sample of 75 such names: 69 without a website, 2 with a site of the owner's business,
  4 undecided.

Idempotent: a run first clears what an earlier run of this stage wrote.
"""
from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

import pandas as pd

from .. import config, paths
from . import contact, impcache, impressum
from .discover import _registered

ROUTES = ("seat", "seat_wide", "public", "absent", "ied_person")
SEAT_SOURCE = "seat_link"
PUBLIC_SOURCE = "wikidata_official"       # website_source and website_verified
ABSENT = "presumed_private"               # website_absent
# a row with one of these has a settled answer (imprint proof, or a weaker route reported on its own line)
SETTLED_VERDICTS = ("name+plz", "name", "llm_judged", "hand_checked", "site_mention", "search_title", PUBLIC_SOURCE)
SMALL_FORMS = ("GbR", "eGbR", "Einzelunternehmen", "e.K.")
PARTNERSHIPS = ("GbR", "eGbR")
# site builders and portals: the registered domain says nothing about who owns the page
HOSTERS = frozenset({"jimdosite.com", "jimdofree.com", "jimdo.com", "wixsite.com", "webnode.page", "business.site",
                     "site123.me", "wordpress.com", "blogspot.com", "weebly.com", "eatbu.com", "ueniweb.com", "hpage.com",
                     "beepworld.de", "de.tl", "google.com", "facebook.com"})
_TOWN_PREFIX = re.compile(r"^(?:stadtverwaltung|gemeindeverwaltung|landeshauptstadt|große kreisstadt|kreisstadt|hansestadt|"
                          r"universitätsstadt|ortsgemeinde|marktgemeinde|stadt|gemeinde|markt|flecken)\s+", re.IGNORECASE)
_DISTRICT_PREFIX = re.compile(r"^(?:landkreis|landratsamt|kreisverwaltung|kreis)\s+", re.IGNORECASE)
_REGIONAL_PREFIX = re.compile(r"^(?:verbandsgemeinde|samtgemeinde|verwaltungsgemeinschaft|amt)\s+", re.IGNORECASE)
_WD_QUERY = """
SELECT ?item ?label ?site ?key ?plz WHERE {
  ?item wdt:%s ?key; wdt:P856 ?site.
  OPTIONAL { ?item rdfs:label ?label. FILTER(LANG(?label) = "de") }
  OPTIONAL { ?item wdt:P281 ?plz. }
}
"""


def public_sites_parquet(data_root: Path) -> Path:
    return data_root / "geoextract" / "web" / "public_sites.parquet"


def _squash(s: object) -> str:
    return re.sub(r"[^a-z0-9äöüß]", "", str(s).lower().replace("straße", "str").replace("strasse", "str"))


def seat_key(street: pd.Series, number: pd.Series, plz: pd.Series) -> pd.Series:
    s = street.fillna("").astype(str).map(_squash)
    h = number.fillna("").astype(str).str.lower().str.replace(" ", "")
    p = plz.fillna("").astype(str).str.strip()
    return (s + "|" + h + "|" + p).where((s != "") & (h != "") & (p != ""))


def load_operators(db: Path) -> pd.DataFrame:
    """Legal-entity operators of the register with their SEAT address (read-only)."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        ops = pd.read_sql("""SELECT Firmenname AS name, Rechtsform AS form, Strasse AS street, Hausnummer AS number,
            Postleitzahl AS plz, Ort AS town, Email AS email FROM market_actors
            WHERE Personenart NOT LIKE '%atürliche%' AND Firmenname IS NOT NULL""", con)
    finally:
        con.close()
    ops["name"] = ops["name"].str.strip()
    return ops


def plan_seat(ops: pd.DataFrame, site_of: dict[str, str], open_names: set[str], imprint_text: dict[str, str]) -> dict[str, str]:
    """name → registered domain of the one website at the operator's seat, proven by that site's imprint.

    ``site_of``: operator name → registered domain of its settled website (names with one domain only)."""
    ops = ops.assign(seat=seat_key(ops["street"], ops["number"], ops["plz"]), reg=ops["name"].map(site_of))
    don = ops[ops["reg"].notna() & ops["seat"].notna() & ~ops["reg"].isin(HOSTERS)]
    per_seat = don.groupby("seat")["reg"].agg(lambda s: s.iloc[0] if s.nunique() == 1 else None).dropna()
    out: dict[str, str] = {}
    cand = ops[ops["name"].isin(open_names) & ops["seat"].isin(set(per_seat.index))]
    for name, seat, street, plz in zip(cand["name"], cand["seat"], cand["street"], cand["plz"]):
        reg = per_seat[seat]
        text = imprint_text.get(reg)
        lead = _squash(street)[:8]
        if not isinstance(text, str) or len(lead) < 5:
            continue
        if str(plz).strip() in text and lead in _squash(text):
            out.setdefault(name, reg)
    return out


ADVISER_RE = re.compile(r"steuerberat|\bstb\b|-stb|wirtschaftspr|rechtsanw|kanzlei|notar|treuhand|steuer|\btax", re.IGNORECASE)
_CHAMBER_RE = re.compile(r"steuerberaterkammer|rechtsanwaltskammer|wirtschaftsprüferkammer|notarkammer", re.IGNORECASE)


def plan_seat_wide(ops: pd.DataFrame, open_names: set[str], cache: pd.DataFrame,
                   places: set[str] | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """Wider seat link (2026-12-27): the operator's seat searched in ALL cached imprints, not only
    in the sites of other operators. → (accepted, candidates), each name → registered domain.

    Accepted: exactly one registered domain shows street + house number + postcode, that address
    is the imprint's OWN address (the extractor's street / postcode fields — an imprint also names
    its hoster, a town hall, a branch), and the site is no tax adviser, law firm, auditor or
    notary (their office is the registered address of many project companies). Hand sample of 94:
    28 related / 2 unrelated / 11 undecided under these guards; without the own-address guard
    15 / 11 / 21. Everything else with exactly one domain is a candidate only.
    ``cache``: host, reg, text, imp_street, imp_plz, imp_legal_name."""
    cache = cache[cache["text"].notna() & (cache["text"].str.len() > 40) & ~cache["reg"].isin(HOSTERS)]
    sq = cache["text"].map(_squash).tolist()
    regs = cache["reg"].tolist()
    by_plz: dict[str, list[int]] = {}
    for k, text in enumerate(cache["text"]):
        for p in set(re.findall(r"(?<!\d)\d{5}(?!\d)", text)):
            by_plz.setdefault(p, []).append(k)
    own_plz = cache["imp_plz"].astype("string").fillna("").tolist()
    own_street = cache["imp_street"].fillna("").map(_squash).tolist()
    owner = cache["imp_legal_name"].fillna("").astype(str).tolist()
    head = cache["text"].str[:6000].tolist()
    accepted: dict[str, str] = {}
    candidates: dict[str, str] = {}
    use = ops[ops["name"].isin(open_names)].drop_duplicates("name")
    for name, street, number, plz in zip(use["name"], use["street"], use["number"], use["plz"]):
        if pd.isna(street) or pd.isna(number) or pd.isna(plz):
            continue
        s, h, p = _squash(street), str(number).lower().replace(" ", ""), str(plz).strip()
        if len(s) < 5 or not h:
            continue
        pat = re.compile(re.escape(s) + r"\.?" + re.escape(h) + r"(?:(?![0-9])|(?=" + re.escape(p) + "))")   # "…weg 49, 04155 …" squashes to digits in a row
        hits = [k for k in by_plz.get(p, []) if pat.search(sq[k])]
        found = {regs[k] for k in hits}
        if len(found) != 1:
            continue
        reg = next(iter(found))
        own = any(own_plz[k] == p and s[:8] in own_street[k] for k in hits)
        adviser = any(ADVISER_RE.search(reg) or ADVISER_RE.search(owner[k]) or _CHAMBER_RE.search(head[k][:3000]) for k in hits)
        ok = own and not adviser
        if ok and places is not None:              # 2026-12-28: the site must be tied to the operator beyond the address
            ok = any(_tied(name, reg, owner[k], head[k], places) for k in hits)
        (accepted if ok else candidates)[name] = reg
    return accepted, candidates


ENERGY_RE = re.compile(r"wind|solar|sonne|photovolt|(?<![a-z])pv|energ|biogas|strom|kraftwerk|regenerativ|erneuerbar|watt|power|oeko|öko",
                       re.IGNORECASE)


def _tied(name: str, reg: str, owner: str, text: str, places: set[str]) -> bool:
    """Beyond the shared address: the domain or the site's legal name carries a distinctive word
    of the operator's name ("Westhoff Energy" → westflowers.de of Westhoff Vertriebsgesellschaft),
    or the site is an energy firm by its name or its imprint text (a developer or manager and its
    project companies). Second hand sample (50 names, 2026-12-28): all 5 unrelated sites were other
    tenants of a business park or office centre and fail this; on both samples it keeps
    44 related / 0 unrelated / 5 undecided and sends 7 related / 5 unrelated / 16 undecided to the
    candidates."""
    from .tophit import label_related
    if label_related(name, reg, places):
        return True
    if (set(contact.distinctive_tokens(name)) - places) & set(contact.distinctive_tokens(owner)):
        return True
    if ENERGY_RE.search(reg.split(".")[0]) or ENERGY_RE.search(owner):
        return True
    return len(ENERGY_RE.findall(text[:6000])) >= 3


def _norm(s: object) -> str:
    return re.sub(r"\s+", " ", str(s).lower().replace("-", " ")).strip()


def public_index(sites: pd.DataFrame) -> dict[tuple[str, str], list[tuple[str, set[str]]]]:
    """(kind, normalised label) → [(website, postcodes)] — one entry per Wikidata item."""
    idx: dict[tuple[str, str], list[tuple[str, set[str]]]] = {}
    use = sites.dropna(subset=["label", "site"])
    for (kind, qid), g in use.groupby(["kind", "qid"]):
        label = _norm(g["label"].iloc[0])
        idx.setdefault((kind, label), []).append((g["site"].iloc[0], set(g["plz"].dropna().astype(str))))
    return idx


def _plz_hit(plz: object, codes: set[str]) -> bool:
    """Wikidata gives one postcode, several, or a range ("44787–44894")."""
    p = str(plz).strip()
    for c in codes:
        ends = re.findall(r"\d{5}", c)
        if p in ends or (len(ends) == 2 and re.search(r"\d{5}\s*[–-]\s*\d{5}", c) and ends[0] <= p <= ends[1]):
            return True
    return False


def _pick(entries: list[tuple[str, set[str]]] | None, plz: object, need_plz: bool = True) -> str | None:
    """The one entry whose postcodes hold the seat's postcode. Town names repeat ("Weiden", "Roth",
    "Herzberg"), so a town is only taken with that proof; a district's full label may stand alone."""
    if not entries:
        return None
    hits = [s for s, pz in entries if _plz_hit(plz, pz)]
    if len(hits) == 1:
        return hits[0]
    return entries[0][0] if not need_plz and len(entries) == 1 else None


def match_public(name: str, form: object, town: object, plz: object, idx: dict) -> tuple[str, str] | None:
    """(website, relation) for a public body, or None. ``own`` = the body itself, ``group`` = its unit."""
    for prefix, kinds in ((_DISTRICT_PREFIX, ("district",)), (_REGIONAL_PREFIX, ("regional",))):
        m = prefix.match(name)
        if m:
            rest = _norm(name[m.end():])
            for kind in kinds:
                for label in (_norm(name), rest):
                    site = _pick(idx.get((kind, label)), plz, need_plz=False)
                    if site:
                        return site, "own"
            return None
    m = _TOWN_PREFIX.match(name)
    seat_town = _norm(town) if isinstance(town, str) else ""
    if m:
        rest = _norm(name[m.end():])
        if rest == seat_town or not seat_town:
            site = _pick(idx.get(("municipality", rest)), plz)
            return (site, "own") if site else None
        if seat_town and (rest + " ").startswith(seat_town + " "):      # "Stadt Bochum Zentrale Dienste"
            site = _pick(idx.get(("municipality", seat_town)), plz)
            return (site, "group") if site else None
        return None
    # a municipal enterprise (legal form "Eigenbetrieb"): the town of its seat stands in its name. Other public
    # bodies are left alone: a university or a state agency in a town is not the town's unit.
    if isinstance(form, str) and form == "Eigenbetrieb" and seat_town and not re.search(
            r"verband|kreis|baden.württemberg|freistaat|\bland\b|\bbund", name.lower()):   # state enterprises share the form
        if re.search(rf"(?<![a-zäöüß]){re.escape(seat_town)}(?![a-zäöüß])", _norm(name)):
            site = _pick(idx.get(("municipality", seat_town)), plz)
            return (site, "group") if site else None
    return None


def plan_public(ops: pd.DataFrame, open_names: set[str], sites: pd.DataFrame) -> dict[str, tuple[str, str]]:
    idx = public_index(sites)
    out: dict[str, tuple[str, str]] = {}
    for r in ops[ops["name"].isin(open_names)].drop_duplicates("name").itertuples():
        hit = match_public(r.name, r.form, r.town, r.plz, idx)
        if hit:
            out[r.name] = hit
    return out


def plan_absent(ops: pd.DataFrame, nosite_names: set[str], providers: set[str]) -> set[str]:
    """Names for which no website is expected (see the module text); every operator of the name must fit."""
    o = ops[ops["name"].isin(nosite_names)].copy()
    dom = o["email"].str.split("@").str[-1].str.lower().str.strip()
    private_box = dom.isin(providers) | dom.map(lambda d: isinstance(d, str) and _registered(d) in providers)
    fits = (o["form"].isin(SMALL_FORMS) & private_box) | (o["form"].isin(PARTNERSHIPS) & dom.isna())
    ok = fits.groupby(o["name"]).all()
    return set(ok[ok].index)


_NOT_PERSON = re.compile(r"(?i)anlage|hof\b|farm\b|mast\b|zucht\b|stall\b|geflügel|gefluegel|\bschwein|ferkel|\bsauen|hähnchen"
                         r"|hennen\b|\beier|agrar|\bguts?\b|betrieb|landwirt|\bgbr\b|\bkg\b|\bohg\b|gmbh|\be\.?\s?k\.?$|\be\.?\s?g\.?$"
                         r"|werk\b|deponie|verwalt|gesellschaft|genossen|gemeinschaft|vermarkt|handel\b|[0-9&+/()]")
_WORD = re.compile(r"^[A-ZÄÖÜ][a-zäöüßé]+(?:-[A-ZÄÖÜ]?[a-zäöüßé]+)*$")


def person_name(name: object, first_names: set[str]) -> bool:
    """A private person's name as the industrial-emissions register writes it: "Surname, First name", or two to
    three name words of which one is a known first name ("Bernd Greiwing", "Wessel Hubert", "Austing gr. Christian").
    Anything with a farm, plant or company word, a digit or a legal form is not."""
    s = " ".join(str(name or "").split())
    if not s or _NOT_PERSON.search(s):
        return False
    words = [w for w in s.replace(",", " ").split() if w.lower() not in ("gr.", "gr", "jun.", "sen.", "jr.", "dr.", "kl.", "zu", "von", "van", "de")]
    if not 2 <= len(words) <= 3 or not all(_WORD.match(w) for w in words):
        return False
    if "," in s:
        return True
    return any(w in first_names for w in words)


def plan_ied_person(gdf: pd.DataFrame) -> set[str]:
    """Names of the industrial-emissions register to mark ``presumed_private``: intensive livestock (activity 6.6),
    a private person's name, no legal form on any row and no website on any row. An ESTIMATE: in the hand sample
    of 2026-12-30, 42 of 43 such names had no website (one undecided)."""
    ied = gdf["source"].astype("string").str.contains("ied", regex=False).fillna(False).astype(bool) & gdf["name"].notna()
    t = gdf.loc[ied, ["name", "ied_activity", "website", "website_absent"]].copy()
    t["name"] = t["name"].astype(str).str.strip()
    cls = gdf.loc[ied, "legal_form_class"].astype("string").fillna("unknown") if "legal_form_class" in gdf.columns else "unknown"
    t["formless"] = (cls == "unknown")
    t["livestock"] = t["ied_activity"].astype("string").fillna("").str.startswith("6.6")
    t["site"] = t["website"].notna() | t["website_absent"].astype("string").fillna("").isin(["hand_checked"])
    g = t.groupby("name").agg(formless=("formless", "all"), livestock=("livestock", "all"), site=("site", "any"))
    pool = g.index[g["formless"] & g["livestock"] & ~g["site"]]
    counts: dict[str, int] = {}
    for n in pool:
        if "," in n and not _NOT_PERSON.search(n):
            for w in n.split(",", 1)[1].split():
                if _WORD.match(w) and len(w) >= 3:
                    counts[w] = counts.get(w, 0) + 1
    first = {w for w, k in counts.items() if k >= 2}
    return {n for n in pool if person_name(n, first)}


def fetch_public(data_root: Path) -> pd.DataFrame:
    """Official websites of German municipalities, districts and associations from Wikidata (≈ 13 MB, CC0)."""
    import requests

    s = requests.Session()
    s.headers.update({"User-Agent": "geoextract/0.1 (official municipality websites)", "Accept": "application/sparql-results+json"})
    frames = []
    for prop, kind in (("P439", "municipality"), ("P440", "district"), ("P1388", "regional")):
        r = s.get("https://query.wikidata.org/sparql", params={"query": _WD_QUERY % prop, "format": "json"}, timeout=180)
        r.raise_for_status()
        rows = [{k: v["value"] for k, v in b.items()} for b in r.json()["results"]["bindings"]]
        frames.append(pd.DataFrame(rows).assign(kind=kind))
        print(f"[settle] wikidata {kind}: {len(rows)} rows, {len(r.content) / 1e6:.1f} MB")
        time.sleep(3)
    df = pd.concat(frames, ignore_index=True)
    df["qid"] = df["item"].str.rsplit("/", n=1).str[-1]
    df = df.drop(columns="item")
    p = public_sites_parquet(data_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    return df


def settled(gdf: pd.DataFrame) -> pd.Series:
    """Rows with a settled website answer."""
    v = gdf["website_verified"].astype("string")
    rel = gdf["website_relation"].astype("string").fillna("")
    absent = gdf["website_absent"].astype("string").fillna("") if "website_absent" in gdf.columns else ""
    return (gdf["website"].notna() & (v.isin(SETTLED_VERDICTS) | (rel == "group"))) | (gdf["website"].isna() & (absent != "")
                                                                                     & (absent != "directories_only"))


def run(data_root: Path, scope: str, source: str = "mastr", routes: tuple[str, ...] = ROUTES, dry_run: bool = False,
        fetch: bool = False, db: Path | None = None) -> pd.DataFrame:
    import geopandas as gpd

    from .. import export
    from .hygiene import host_of
    t0 = time.time()
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    impressum.ensure_columns(gdf)
    for c in ("website_relation", "website_absent"):
        if c not in gdf.columns:
            gdf[c] = pd.array([None] * len(gdf), dtype="string")
    prev = gdf["website_source"].isin((SEAT_SOURCE, PUBLIC_SOURCE))
    if prev.any():
        for c in ("website", "website_host", "website_kind", "website_source", "website_verified", "website_verified_at",
                  "website_score", "website_relation"):
            gdf.loc[prev, c] = pd.NA
    was_absent = gdf["website_absent"].astype("string") == ABSENT
    gdf.loc[was_absent, "website_absent"] = pd.NA
    if prev.any() or was_absent.any():
        print(f"[settle] reset {int(prev.sum())} website rows and {int(was_absent.sum())} absent rows of an earlier run")

    part = gdf["source"].astype("string").str.contains(source, regex=False).fillna(False).astype(bool) & gdf["name"].notna()
    names = gdf.loc[part, "name"].astype(str).str.strip()
    ok = settled(gdf)
    done = set(names[ok.loc[names.index]])
    open_names = set(names) - done
    has_site = set(names[gdf.loc[names.index, "website"].notna()])
    ops = load_operators(db or data_root / "raw" / "mastr" / "mastr.db")
    stats = {"open names": len(open_names)}
    web: dict[str, tuple[str, str, str]] = {}       # name → (website, relation, route)
    absent: set[str] = set()

    if "public" in routes:
        p = public_sites_parquet(data_root)
        sites = fetch_public(data_root) if fetch else (pd.read_parquet(p) if p.exists() else None)
        if sites is None:
            print("[settle] no official-website list (run once with --fetch): route public skipped")
        else:
            for n, (url, rel) in plan_public(ops, open_names, sites).items():
                web[n] = (url, rel, "public")
    if "seat" in routes:
        good = gdf.loc[part & ok & gdf["website_host"].notna(), ["name", "website_host", "website"]]
        good = good.assign(reg=good["website_host"].map(lambda h: _registered(contact._bare(h) or "")), name=good["name"].str.strip())
        site_of = good.groupby("name")["reg"].agg(lambda s: s.iloc[0] if s.nunique() == 1 else None).dropna().to_dict()
        url_of = good.drop_duplicates("reg").set_index("reg")["website"].to_dict()
        wanted = set(site_of.values())
        # hosts first (no texts), then the texts of the wanted domains only
        names_ = impcache.read(data_root, columns=["host"])
        names_["reg"] = names_["host"].map(lambda h: _registered(contact._bare(h) or ""))
        names_ = names_[names_["reg"].isin(wanted)]
        cache = impcache.read(data_root, hosts=set(names_["host"]), columns=["host", "text"]).dropna(subset=["text"])
        cache = cache.merge(names_, on="host")
        text = cache.groupby("reg")["text"].agg(" ".join).to_dict()
        for n, reg in plan_seat(ops, site_of, open_names - set(web), text).items():
            web[n] = (url_of.get(reg, f"https://{reg}"), "group", "seat")
    cand_of: dict[str, str] = {}
    if "seat_wide" in routes:
        # the wide route searches every imprint text; only its five columns are loaded
        wide = impcache.read(data_root, columns=["host", "text", "imp_street", "imp_plz", "imp_legal_name"])
        wide = wide.reindex(columns=["host", "text", "imp_street", "imp_plz", "imp_legal_name"]).dropna(subset=["text"])
        wide["reg"] = wide["host"].map(lambda h: _registered(contact._bare(h) or ""))
        from . import search
        acc, cand_of = plan_seat_wide(ops, open_names - set(web), wide, places=search.place_keys(gdf, data_root))
        for n, reg in acc.items():
            web[n] = (f"https://{reg}", "group", "seat_wide")
        stats["seat_wide, candidate only"] = len(cand_of)
    if "absent" in routes:
        absent = plan_absent(ops, open_names - has_site - set(web), set(config.WEBSITE_MAIL_PROVIDER_HOSTS))
        if "legal_form_class" in gdf.columns:      # owner communities, communities of heirs: no organisation behind the name
            comm = set(names[(gdf.loc[names.index, "legal_form_class"] == "community").fillna(False)])
            stats["absent, community"] = len((comm & open_names) - has_site - set(web) - absent)
            absent |= (comm & open_names) - has_site - set(web)

    persons: set[str] = set()
    if "ied_person" in routes and "ied_activity" in gdf.columns:
        persons = plan_ied_person(gdf)
        stats["ied_person"] = len(persons)

    for route in ("public", "seat", "seat_wide"):
        stats[route] = sum(1 for v in web.values() if v[2] == route)
    stats["absent"] = len(absent)
    print(f"[settle] {scope} / {source}: {stats} ({time.time() - t0:.0f} s)")
    if dry_run:
        gdf.attrs["settle_plan"] = {"web": web, "absent": absent}
        return gdf

    today = time.strftime("%Y-%m-%d")
    key = gdf["name"].astype("string").str.strip()
    v = gdf["website_verified"].astype("string")
    free = gdf["website"].isna() | (v.notna() & v.isin(contact.DEAD_VERDICTS))      # no site, or a dead one
    n_rows = 0
    for i in gdf.index[part & key.isin(set(web)) & free & ~ok]:
        url, rel, route = web[key.at[i]]
        if pd.notna(gdf.at[i, "website"]):
            impressum.keep_replaced(gdf, i)
        gdf.at[i, "website"] = url
        gdf.at[i, "website_host"] = host_of(url)
        gdf.at[i, "website_kind"] = "group" if rel == "group" else "own"
        gdf.at[i, "website_relation"] = rel
        gdf.at[i, "website_source"] = SEAT_SOURCE if route.startswith("seat") else PUBLIC_SOURCE
        gdf.at[i, "website_verified"] = pd.NA if route.startswith("seat") else PUBLIC_SOURCE
        gdf.at[i, "website_verified_at"] = today
        gdf.at[i, "website_absent"] = pd.NA
        n_rows += 1
    if cand_of:           # one domain shows the seat, but not as its own address or it is an adviser: a candidate, not the website
        if "website_candidate" not in gdf.columns:
            gdf["website_candidate"] = pd.array([None] * len(gdf), dtype="string")
        rows_cand = part & key.isin(set(cand_of)) & gdf["website"].isna() & gdf["website_candidate"].isna()
        gdf.loc[rows_cand, "website_candidate"] = "https://" + key[rows_cand].map(cand_of)
        print(f"[settle] kept as website_candidate: {int(rows_cand.sum())} rows")
    rows_absent = part & key.isin(absent) & gdf["website"].isna()
    gdf.loc[rows_absent, "website_absent"] = ABSENT
    if persons:
        ied = gdf["source"].astype("string").str.contains("ied", regex=False).fillna(False).astype(bool)
        rows_p = ied & key.isin(persons) & gdf["website"].isna() & (gdf["website_absent"].astype("string").fillna("") != "hand_checked")
        gdf.loc[rows_p, "website_absent"] = ABSENT
        rows_absent = rows_absent | rows_p
    print(f"[settle] written: {n_rows} website rows, {int(rows_absent.sum())} rows marked {ABSENT}")
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    return gdf


__all__ = [
    "ABSENT",
    "PUBLIC_SOURCE",
    "ROUTES",
    "SEAT_SOURCE",
    "SETTLED_VERDICTS",
    "fetch_public",
    "load_operators",
    "match_public",
    "person_name",
    "plan_absent",
    "plan_ied_person",
    "plan_public",
    "plan_seat",
    "plan_seat_wide",
    "public_index",
    "run",
    "settled",
]
