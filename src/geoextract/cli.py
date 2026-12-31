"""geoextract CLI: extract | classify | export | run — spec §A4/§C6.

`classify` lands with Part C; until then it exits with a clear message.
"""
from __future__ import annotations

import argparse
import sys


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--data-dir", default=None,
                   help="data root (default: $GEOEXTRACT_DATA_DIR or ./data)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="geoextract",
        description="Bottom-up extraction of German companies from open geodata.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_extract = sub.add_parser("extract", help="companies from geodata → canonical table")
    p_extract.add_argument("--states", default="bremen",
                           help='comma-separated Bundesländer (names or codes), or "all"')
    p_extract.add_argument("--sources", default="osm,ied,abwaerme,overture,mastr",
                           help="comma-separated sources (osm,ied,abwaerme,overture,…)")
    p_extract.add_argument("--skip-download", action="store_true",
                           help="fail instead of downloading missing PBFs")
    _add_common(p_extract)

    p_classify = sub.add_parser("classify", help="websites/tags/registers → NACE codes")
    p_classify.add_argument("--scope", default="bremen")
    p_classify.add_argument("--mode", choices=["ai", "traditional"], default="ai")
    p_classify.add_argument("--limit", type=int, default=None)
    p_classify.add_argument("--industrial-only", action="store_true")
    _add_common(p_classify)

    p_export = sub.add_parser("export", help="map parquet (EPSG:3857) + summary JSON")
    p_export.add_argument("--scope", default="bremen")
    _add_common(p_export)

    p_reg = sub.add_parser("register", help="register + website pipeline (item 6): register side")
    reg_sub = p_reg.add_subparsers(dest="register_cmd", required=True)
    p_reg_build = reg_sub.add_parser("build", help="bulk register files → hr_companies/hr_names parquet")
    p_reg_build.add_argument("--sources", default="hr2022,hr2019,gleif",
                             help="comma-separated: hr2022 (handelsregister.db), hr2019 (OKFN dump), gleif")
    p_reg_build.add_argument("--force", action="store_true", help="rebuild existing parquet files")
    _add_common(p_reg_build)
    p_reg_match = reg_sub.add_parser("match", help="join the merged table to the register tables (name + postcode)")
    p_reg_match.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_reg_match.add_argument("--sources", default="hr2022,gleif,hr2019", help="register sources to use")
    p_reg_match.add_argument("--refresh", action="store_true", help="redo the name join even when its cache matches the table")
    _add_common(p_reg_match)
    p_reg_rec = reg_sub.add_parser("reconcile", help="register → map diff: register-only companies, geocoded offline")
    p_reg_rec.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    _add_common(p_reg_rec)
    p_reg_fc = reg_sub.add_parser("forms", help="legal-form class per row (private / cooperative / public / foreign / "
                                                "community / other / unknown) from legal form, legal name, name")
    p_reg_fc.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_reg_fc.add_argument("--sources", default="mastr,abwaerme", help="datasets whose rows are classified; all = every named row")
    p_reg_fc.add_argument("--dry-run", action="store_true", help="count only, no write")
    _add_common(p_reg_fc)
    p_reg_ek = reg_sub.add_parser("kinds", help="kind of every row: organisation / object / unclear, from the datasets, "
                                                "the legal form, a register match and the category")
    p_reg_ek.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_reg_ek.add_argument("--dry-run", action="store_true", help="count only, no write")
    _add_common(p_reg_ek)

    p_raw = sub.add_parser("raw", help="verbatim source records behind the map entities (rawrecords.py)")
    raw_sub = p_raw.add_subparsers(dest="raw_cmd", required=True)
    p_raw_build = raw_sub.add_parser("build", help="write <source>_raw_DE.parquet from the local raw data (offline)")
    p_raw_build.add_argument("--sources", default="ied,mastr,register", help="comma-separated: ied, mastr, register")
    _add_common(p_raw_build)

    p_car = sub.add_parser("carry", help="after a rebuild of the merged table: carry the website results (verdicts, "
                                         "found sites, hand checks, group links, candidates) over from the old table")
    p_car.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_car.add_argument("--from", dest="source", required=True, help="the earlier merged table (…_4326.parquet)")
    p_car.add_argument("--dry-run", action="store_true", help="count only, no write")
    _add_common(p_car)
    p_att = sub.add_parser("attach", help="attach association member lists and emissions-trading installations "
                                          "to the merged table (match, link, append, attach.py)")
    p_att.add_argument("--scope", default="DE", help='state (name/code) or "DE"')
    p_att.add_argument("--sources", default="associations,ets", help="comma-separated: associations, ets")
    p_att.add_argument("--dry-run", action="store_true", help="count only, no write")
    p_att.add_argument("--verify", action="store_true",
                       help="instead of attaching: imprint check of the websites the stage wrote (network)")
    _add_common(p_att)

    p_wd = sub.add_parser("wikidata", help="item 6c: enrich the merged table from Wikidata items")
    wd_sub = p_wd.add_subparsers(dest="wd_cmd", required=True)
    p_wd_enrich = wd_sub.add_parser("enrich", help="fetch missing items (SPARQL, cached) and write wd_* columns")
    p_wd_enrich.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_wd_enrich.add_argument("--no-fetch", action="store_true", help="only apply the cached items")
    _add_common(p_wd_enrich)

    p_web = sub.add_parser("web", help="register + website pipeline (item 6): website side")
    web_sub = p_web.add_subparsers(dest="web_cmd", required=True)
    p_web_hyg = web_sub.add_parser("hygiene", help="normalise URLs, split own sites from listings")
    p_web_hyg.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_hyg.add_argument("--no-propagate", action="store_true",
                           help="do not copy URLs between rows with equal name key + postcode")
    _add_common(p_web_hyg)
    p_web_disc = web_sub.add_parser("discover", help="stage 3b: guess domains from names, DNS + one verifying fetch")
    p_web_disc.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_disc.add_argument("--all", action="store_true", help="all named rows without a site (default: industrial only)")
    p_web_disc.add_argument("--limit", type=int, default=None)
    p_web_disc.add_argument("--dry-run", action="store_true", help="candidates + DNS only, no page fetches, no write")
    p_web_disc.add_argument("--workers", type=int, default=8, help="fetch threads in total (processes of 4)")
    _add_common(p_web_disc)
    p_web_imp = web_sub.add_parser("impressum", help="stage 1: fetch the imprint of every own website, extract the legal fields")
    p_web_imp.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_imp.add_argument("--all", action="store_true", help="all own-website rows (default: industrial only)")
    p_web_imp.add_argument("--organisations", action="store_true",
                           help="only rows of entity kind organisation (no objects, places or unclear rows)")
    p_web_imp.add_argument("--unchecked", action="store_true",
                           help="only rows without a verdict; rows judged by any earlier stage stay untouched")
    p_web_imp.add_argument("--limit", type=int, default=None)
    p_web_imp.add_argument("--workers", type=int, default=8)
    p_web_imp.add_argument("--refetch", action="store_true", help="ignore the host cache")
    p_web_imp.add_argument("--reextract", action="store_true", help="re-run the extractor on the cached imprint texts (no network)")
    _add_common(p_web_imp)
    p_web_ct = web_sub.add_parser("contact", help="stage 3e: websites from the company's own contact data "
                                                  "(e-mail domain, phone, imprint name) + website_relation own | group")
    p_web_ct.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_ct.add_argument("--all", action="store_true", help="all named rows without a verified site (default: industrial only)")
    p_web_ct.add_argument("--limit", type=int, default=None)
    p_web_ct.add_argument("--workers", type=int, default=8)
    p_web_ct.add_argument("--dry-run", action="store_true", help="candidates only, no fetch, no write")
    p_web_ct.add_argument("--shared", action="store_true", help="instead: imprint check for the unchecked rows on shared "
                                                               "hosts (website_kind chain)")
    p_web_ct.add_argument("--source", default=None, help="with --shared: only rows whose source names this dataset, e.g. mastr")
    _add_common(p_web_ct)
    p_web_rc = web_sub.add_parser("recheck", help="stage 1b: second imprint pass for unconfirmed websites (tolerant name "
                                                  "comparison, better imprint finder, browser retry for refused fetches)")
    p_web_rc.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_rc.add_argument("--source", default=None, help="only rows whose source names this dataset, e.g. mastr")
    p_web_rc.add_argument("--workers", type=int, default=16)
    p_web_rc.add_argument("--browser-workers", type=int, default=6)
    p_web_rc.add_argument("--no-browser", action="store_true", help="skip the Chromium retry")
    p_web_rc.add_argument("--no-static", action="store_true", help="skip the plain re-fetch")
    p_web_rc.add_argument("--no-group", action="store_true", help="an imprint naming another entity stays undecided (no group claim)")
    p_web_rc.add_argument("--map-orgs", action="store_true",
                          help="only organisation rows of the map sources (no register dataset, no objects / places)")
    p_web_rc.add_argument("--no-archive", action="store_true", help="skip the Internet Archive copy for sites that refuse the fetch")
    p_web_rc.add_argument("--no-fetch", action="store_true", help="only re-compare the imprints already cached")
    p_web_rc.add_argument("--dry-run", action="store_true", help="counts only, no fetch, no write")
    _add_common(p_web_rc)
    p_web_ch = web_sub.add_parser("chains", help="stage 3j: a branch without a website takes the site of its chain "
                                                 "(map sources; no network)")
    p_web_ch.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_ch.add_argument("--donors", default=None, help='count the evidence in this table, e.g. "DE" for a state run')
    p_web_ch.add_argument("--review", default=None, help="write the accepted chain names to this csv file")
    p_web_ch.add_argument("--dry-run", action="store_true", help="plan and list, no table write")
    p_web_ch.add_argument("--data-dir", default=None)
    p_web_kn = web_sub.add_parser("kin", help="stage 3k: map rows whose imprint names another entity — group site when "
                                              "the domain or another row on the host carries the name (no network)")
    p_web_kn.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_kn.add_argument("--review", default=None, help="write every judged row to this csv file")
    p_web_kn.add_argument("--dry-run", action="store_true", help="count and list, no table write")
    p_web_kn.add_argument("--data-dir", default=None)
    p_web_sb =web_sub.add_parser("siblings", help="stage 3f: websites from rows with the same name or the same brand "
                                                   "word (no network)")
    p_web_sb.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_sb.add_argument("--source", default=None, help="only rows whose source names this dataset, e.g. abwaerme")
    p_web_sb.add_argument("--dry-run", action="store_true", help="plan only, no write")
    _add_common(p_web_sb)
    p_web_op = web_sub.add_parser("operators", help="websites of the operating companies behind industrial-emissions "
                                                    "plants, from the cached search answers (no table write)")
    p_web_op.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_op.add_argument("--workers", type=int, default=8)
    p_web_op.add_argument("--deep", action="store_true", help="browser and Internet Archive for pages the plain fetch cannot read")
    p_web_op.add_argument("--dry-run", action="store_true", help="counts only, no fetch")
    _add_common(p_web_op)
    p_web_hu = web_sub.add_parser("hunt", help="stage 3g: targeted website hunt for one part of the table (revive dead "
                                               "hosts, e-mail domain, cached imprint texts, wider domain guesses)")
    p_web_hu.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_hu.add_argument("--sources", default="mastr,abwaerme", help="datasets, comma-separated (default: mastr,abwaerme)")
    p_web_hu.add_argument("--all-mastr", action="store_true", help="energy-register rows without a WZ code too")
    p_web_hu.add_argument("--routes", default=None, help="comma-separated subset of revive,email,imprint_text,guess")
    p_web_hu.add_argument("--workers", type=int, default=8)
    p_web_hu.add_argument("--dry-run", action="store_true", help="no fetch, no write")
    p_web_hu.add_argument("--no-group", action="store_true", help="revive: an imprint naming another entity stays undecided")
    p_web_hu.add_argument("--map-orgs", action="store_true",
                          help="only organisation rows of the map sources (no register dataset, no objects / places)")
    _add_common(p_web_hu)
    p_web_th = web_sub.add_parser("tophit", help="stage 3h: top search hit from the cached answers as website when the "
                                                 "site or the result names the company (no imprint proof needed)")
    p_web_th.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_th.add_argument("--source", default="abwaerme", help="dataset whose rows without a usable site are treated")
    p_web_th.add_argument("--workers", type=int, default=8)
    p_web_th.add_argument("--review", default=None, help="write the decision per company name to this csv file")
    p_web_th.add_argument("--dry-run", action="store_true", help="judge and list, no table write")
    p_web_th.add_argument("--deep", action="store_true", help="browser and Internet Archive for pages the plain fetch cannot read")
    p_web_th.add_argument("--cases", default=None, help="write one JSON line per name without an imprint-verified site "
                                                        "(search results + page excerpts) to this file")
    p_web_th.add_argument("--judgement", default=None, help="apply this JSON list of verdicts on the --cases file "
                                                            "(no fetch; written as llm_judged, not imprint-verified)")
    p_web_th.add_argument("--unconfirmed", action="store_true", help="treat the rows with a living but unconfirmed or "
                                                                     "unchecked site instead of the rows without one")
    p_web_th.add_argument("--hand", default=None, help="apply this JSON list of hand-check results (site, or no_website)")
    _add_common(p_web_th)
    p_web_st = web_sub.add_parser("settle", help="stage 3i: settled answers for energy-register operators without a "
                                                 "website (group site by shared seat, official town site, no website expected)")
    p_web_st.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_st.add_argument("--source", default="mastr", help="dataset whose rows are treated (default: mastr)")
    p_web_st.add_argument("--routes", default=None, help="comma-separated subset of seat,seat_wide,public,absent")
    p_web_st.add_argument("--fetch", action="store_true", help="download the official-website list from Wikidata (about 13 MB)")
    p_web_st.add_argument("--dry-run", action="store_true", help="plan only, no write")
    _add_common(p_web_st)
    p_web_cc =web_sub.add_parser("ccindex", help="stage 3c: website candidates from the Common Crawl .de domain list")
    p_web_cc.add_argument("cc_cmd", choices=["build", "match"], help="build the sorted .de index / match companies against it")
    p_web_cc.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_cc.add_argument("--all", action="store_true", help="all named rows without a verified site (default: industrial only)")
    p_web_cc.add_argument("--limit", type=int, default=None)
    p_web_cc.add_argument("--workers", type=int, default=8)
    p_web_cc.add_argument("--dry-run", action="store_true", help="candidates only, no fetch, no write")
    _add_common(p_web_cc)
    p_web_se = web_sub.add_parser("search", help="stage 3d: website discovery through the local SearXNG (train the ranker / run it)")
    p_web_se.add_argument("se_cmd", choices=["train", "run"], help="train on companies with a verified site / apply to the residual")
    p_web_se.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_web_se.add_argument("--all", action="store_true", help="all named rows (default: industrial only for run; all verified rows for train)")
    p_web_se.add_argument("--limit", type=int, default=None)
    p_web_se.add_argument("--topk", type=int, default=3, help="hosts fetched per company for imprint verification")
    p_web_se.add_argument("--threshold", type=float, default=0.3, help="minimum ranker probability of a host to be fetched")
    p_web_se.add_argument("--workers", type=int, default=8)
    p_web_se.add_argument("--dry-run", action="store_true", help="queries + ranking only, no imprint fetch, no write")
    p_web_se.add_argument("--register-backed", action="store_true", help="run: only companies joined to a register company")
    p_web_se.add_argument("--cached-only", action="store_true", help="train: no network, only companies with cached answers")
    p_web_se.add_argument("--source", default=None, help="run: only rows of this dataset (e.g. mastr); other rows keep their result")
    p_web_se.add_argument("--ids-file", default=None, help="run: only the company ids listed in this file (one per line)")
    _add_common(p_web_se)

    p_serve = sub.add_parser("serve", help="serve the merged table (item 7): build / api / push")
    serve_sub = p_serve.add_subparsers(dest="serve_cmd", required=True)
    p_serve_build = serve_sub.add_parser("build", help="merged table → flat/full parquet, extracts, tiles, manifest")
    p_serve_build.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_serve_build.add_argument("--version", default=None, help="version label (default: merged_at)")
    p_serve_build.add_argument("--no-tiles", action="store_true", help="skip the PMTiles build")
    p_serve_build.add_argument("--force", action="store_true", help="rebuild an existing version")
    _add_common(p_serve_build)
    p_serve_dev = serve_sub.add_parser("dev", help="local map + JSON endpoints for a serve build (stdlib)")
    p_serve_dev.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_serve_dev.add_argument("--version", default=None, help="serve version dir (default: latest)")
    p_serve_dev.add_argument("--port", type=int, default=8765)
    _add_common(p_serve_dev)
    p_serve_api = serve_sub.add_parser("api", help="FastAPI + DuckDB API + map page (extra: serve)")
    p_serve_api.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_serve_api.add_argument("--version", default=None, help="serve version dir (default: latest)")
    p_serve_api.add_argument("--port", type=int, default=8791)
    p_serve_api.add_argument("--host", default="127.0.0.1")
    _add_common(p_serve_api)
    p_serve_pull = serve_sub.add_parser(
        "pull", help="copy the served version from a running server (password in GEO_PW), checksummed + resumable")
    p_serve_pull.add_argument("--url", required=True, help="server address, e.g. https://companies.example.org")
    p_serve_pull.add_argument("--scope", default="DE", help='state (name/code) or "DE"')
    _add_common(p_serve_pull)

    p_run = sub.add_parser("run", help="chain extract → classify → export")
    p_run.add_argument("--scope", default="bremen", help='state (name/code) or "DE"')
    p_run.add_argument("--sources", default="osm,ied,abwaerme,overture,mastr")
    _add_common(p_run)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "extract":
        from .pipeline import run_extract
        return run_extract(states=args.states, sources=args.sources,
                           data_dir=args.data_dir, skip_download=args.skip_download)
    if args.command == "export":
        from .pipeline import run_export
        return run_export(scope=args.scope, data_dir=args.data_dir)
    if args.command == "run":
        from .pipeline import run_all
        return run_all(scope=args.scope, sources=args.sources, data_dir=args.data_dir)
    if args.command == "attach":
        from . import attach
        from . import config as _config
        from . import paths as _paths
        if args.verify:
            attach.verify(_paths.data_root(args.data_dir), _config.scope_name(args.scope),
                          tuple(s.strip() for s in args.sources.split(",") if s.strip()))
            return 0
        attach.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope),
                   tuple(s.strip() for s in args.sources.split(",") if s.strip()), dry_run=args.dry_run)
        return 0
    if args.command == "raw" and args.raw_cmd == "build":
        from . import paths as _paths
        from . import rawrecords
        written = rawrecords.build(_paths.data_root(args.data_dir),
                                   [x.strip() for x in args.sources.split(",") if x.strip()])
        for p in written:
            print(f"[out] {p}")
        return 0 if written else 1
    if args.command == "register" and args.register_cmd == "build":
        from . import paths as _paths
        from .register import build as register_build
        written = register_build.build(_paths.data_root(args.data_dir),
                                       [x.strip() for x in args.sources.split(",") if x.strip()],
                                       force=args.force)
        for p in written:
            print(f"[out] {p}")
        return 0 if written else 1
    if args.command == "register" and args.register_cmd == "match":
        from . import config as _config
        from . import paths as _paths
        from .register import match as register_match
        register_match.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope),
                           [x.strip() for x in args.sources.split(",") if x.strip()], refresh=args.refresh)
        return 0
    if args.command == "register" and args.register_cmd == "reconcile":
        from . import config as _config
        from . import paths as _paths
        from .register import reconcile as register_reconcile
        slugs = _config.resolve_states(args.scope if args.scope != "DE" else "all")
        register_reconcile.reconcile(_paths.data_root(args.data_dir), _config.scope_name(args.scope), slugs)
        return 0
    if args.command == "register" and args.register_cmd == "kinds":
        from . import config as _config
        from . import paths as _paths
        from .register import entitykind
        entitykind.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope), dry_run=args.dry_run)
        return 0
    if args.command == "register" and args.register_cmd == "forms":
        from . import config as _config
        from . import paths as _paths
        from .register import formclass
        formclass.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope),
                      tuple(s.strip() for s in args.sources.split(",") if s.strip()), dry_run=args.dry_run)
        return 0
    if args.command == "wikidata" and args.wd_cmd == "enrich":
        from . import config as _config
        from . import paths as _paths
        from .sources import wikidata as wikidata_source
        wikidata_source.enrich(_paths.data_root(args.data_dir), _config.scope_name(args.scope), fetch=not args.no_fetch)
        return 0
    if args.command == "web" and args.web_cmd == "discover":
        from . import config as _config
        from . import paths as _paths
        from .web import discover as web_discover
        web_discover.discover(_paths.data_root(args.data_dir), _config.scope_name(args.scope),
                              industrial_only=not args.all, limit=args.limit, dry_run=args.dry_run, workers=args.workers)
        return 0
    if args.command == "web" and args.web_cmd == "impressum":
        from . import config as _config
        from . import paths as _paths
        from .web import impressum as web_impressum
        web_impressum.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope),
                          industrial_only=not args.all, limit=args.limit, workers=args.workers, refetch=args.refetch,
                          reextract=args.reextract, kinds=("organisation",) if args.organisations else None,
                          unchecked_only=args.unchecked)
        return 0
    if args.command == "web" and args.web_cmd == "contact":
        from . import config as _config
        from . import paths as _paths
        from .web import contact as web_contact
        if args.shared:
            web_contact.check_shared(_paths.data_root(args.data_dir), _config.scope_name(args.scope), source=args.source,
                                     workers=args.workers, dry_run=args.dry_run)
            return 0
        web_contact.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope),
                        industrial_only=not args.all, limit=args.limit, workers=args.workers, dry_run=args.dry_run)
        return 0
    if args.command == "web" and args.web_cmd == "recheck":
        from . import config as _config
        from . import paths as _paths
        from .web import recheck as web_recheck
        web_recheck.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope), source=args.source,
                        workers=args.workers, browser=not args.no_browser, browser_workers=args.browser_workers,
                        fetch=not args.no_fetch, dry_run=args.dry_run, archive=not args.no_archive,
                        static=not args.no_static, group=not args.no_group, map_orgs=args.map_orgs)
        return 0
    if args.command == "web" and args.web_cmd == "kin":
        from pathlib import Path as _Path

        from . import config as _config
        from . import paths as _paths
        from .web import kin as web_kin
        web_kin.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope), dry_run=args.dry_run,
                    review=_Path(args.review) if args.review else None)
        return 0
    if args.command == "web" and args.web_cmd == "chains":
        from pathlib import Path as _Path

        from . import config as _config
        from . import paths as _paths
        from .web import chains as web_chains
        web_chains.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope),
                       donor_scope=_config.scope_name(args.donors) if args.donors else None, dry_run=args.dry_run,
                       review=_Path(args.review) if args.review else None)
        return 0
    if args.command == "web" and args.web_cmd == "siblings":
        from . import config as _config
        from . import paths as _paths
        from .web import siblings as web_siblings
        web_siblings.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope), source=args.source,
                         dry_run=args.dry_run)
        return 0
    if args.command == "carry":
        from pathlib import Path as _Path

        from . import carry
        from . import config as _config
        from . import paths as _paths
        carry.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope), _Path(args.source), dry_run=args.dry_run)
        return 0
    if args.command == "web" and args.web_cmd == "operators":
        from . import config as _config
        from . import paths as _paths
        from .web import operators as web_operators
        web_operators.find(_paths.data_root(args.data_dir), _config.scope_name(args.scope), workers=args.workers,
                           deep=args.deep, dry_run=args.dry_run)
        return 0
    if args.command == "web" and args.web_cmd == "hunt":
        from . import config as _config
        from . import paths as _paths
        from .web import hunt as web_hunt
        web_hunt.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope),
                     sources=[s.strip() for s in args.sources.split(",") if s.strip()], wz_only=not args.all_mastr,
                     routes=tuple(r.strip() for r in args.routes.split(",")) if args.routes else web_hunt.ROUTES,
                     workers=args.workers, dry_run=args.dry_run, group=not args.no_group, map_orgs=args.map_orgs)
        return 0
    if args.command == "web" and args.web_cmd == "tophit":
        from pathlib import Path as _Path

        from . import config as _config
        from . import paths as _paths
        from .web import tophit as web_tophit
        if args.hand:
            web_tophit.apply_hand(_paths.data_root(args.data_dir), _config.scope_name(args.scope), args.source,
                                  _Path(args.hand), dry_run=args.dry_run, unconfirmed=args.unconfirmed)
            return 0
        if args.judgement:
            web_tophit.apply_judgement(_paths.data_root(args.data_dir), _config.scope_name(args.scope), args.source,
                                       _Path(args.cases), _Path(args.judgement), dry_run=args.dry_run,
                                       review=_Path(args.review) if args.review else None, unconfirmed=args.unconfirmed)
            return 0
        web_tophit.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope), source=args.source,
                       workers=args.workers, dry_run=args.dry_run, review=_Path(args.review) if args.review else None,
                       deep=args.deep, cases=_Path(args.cases) if args.cases else None, unconfirmed=args.unconfirmed)
        return 0
    if args.command == "web" and args.web_cmd == "settle":
        from . import config as _config
        from . import paths as _paths
        from .web import settle as web_settle
        web_settle.run(_paths.data_root(args.data_dir), _config.scope_name(args.scope), source=args.source,
                       routes=tuple(r.strip() for r in args.routes.split(",")) if args.routes else web_settle.ROUTES,
                       dry_run=args.dry_run, fetch=args.fetch)
        return 0
    if args.command == "web" and args.web_cmd == "ccindex":
        from . import config as _config
        from . import paths as _paths
        from .web import ccindex
        root = _paths.data_root(args.data_dir)
        if args.cc_cmd == "build":
            ccindex.build(root)
        else:
            ccindex.match(root, _config.scope_name(args.scope), industrial_only=not args.all, limit=args.limit,
                          workers=args.workers, dry_run=args.dry_run)
        return 0
    if args.command == "web" and args.web_cmd == "search":
        from . import config as _config
        from . import paths as _paths
        from .web import search as web_search
        root, scope = _paths.data_root(args.data_dir), _config.scope_name(args.scope)
        if args.se_cmd == "train":
            web_search.train(root, scope, industrial_only=False, limit=args.limit, cached_only=args.cached_only)
        else:
            ids = None
            if args.ids_file:
                with open(args.ids_file, encoding="utf-8") as fh:
                    ids = {line.strip() for line in fh if line.strip()}
            web_search.run(root, scope, industrial_only=not args.all, limit=args.limit, topk=args.topk,
                           threshold=args.threshold, workers=args.workers, dry_run=args.dry_run,
                           register_backed=args.register_backed, source=args.source, ids=ids)
        return 0
    if args.command == "web" and args.web_cmd == "hygiene":
        from .pipeline import run_web_hygiene
        return run_web_hygiene(scope=args.scope, data_dir=args.data_dir,
                               propagate=not args.no_propagate)
    if args.command == "serve" and args.serve_cmd == "build":
        from . import config as _config
        from . import paths as _paths
        from .serve import build as serve_build
        scope = _config.scope_name(args.scope)
        out = serve_build.build(_paths.data_root(args.data_dir), scope, version=args.version,
                                tiles=not args.no_tiles, force=args.force)
        print(f"[out] {out}")
        return 0
    if args.command == "serve" and args.serve_cmd == "dev":
        from . import config as _config
        from . import paths as _paths
        from .serve import dev as serve_dev
        scope = _config.scope_name(args.scope)
        return serve_dev.main(_paths.data_root(args.data_dir), scope, args.version, args.port)
    if args.command == "serve" and args.serve_cmd == "api":
        from . import config as _config
        from . import paths as _paths
        from .serve import api as serve_api
        scope = _config.scope_name(args.scope)
        return serve_api.main(_paths.data_root(args.data_dir), scope, args.version, args.port, args.host)
    if args.command == "serve" and args.serve_cmd == "pull":
        from . import config as _config
        from . import paths as _paths
        from .serve import pull as serve_pull
        try:
            out = serve_pull.pull(_paths.data_root(args.data_dir), _config.scope_name(args.scope), args.url)
        except serve_pull.PullError as exc:
            print(f"[pull] FAILED: {exc}", file=sys.stderr)
            return 1
        print(f"[out] {out}")
        return 0
    if args.command == "classify":
        print("geoextract classify is Part C — not implemented yet (see GEOEXTRACT_SPEC.md).",
              file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
