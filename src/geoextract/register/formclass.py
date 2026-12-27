"""Legal-form class of a table row: what kind of entity stands behind the name (2026-12-27).

``legal_form_class`` sorts the many legal-form labels into a few classes, so the website
statistics and the searches can say which names are organisations:

* ``private``      — the German private-law forms: GmbH, UG, AG, KGaA, SE, OHG, KG, GbR / eGbR,
  PartG, the hybrids (GmbH & Co. KG …), e.V., e.K., Einzelunternehmen (sole proprietorship),
  gGmbH, Stiftung (private-law foundation), VVaG, EWIV
* ``cooperative``  — eG
* ``public``       — Körperschaft / Anstalt / Stiftung des öffentlichen Rechts, Eigenbetrieb,
  towns, districts, Zweckverband, Kommunalunternehmen
* ``foreign``      — foreign forms (ApS, I/S, K/S, S.à r.l., B.V., Ltd., LLP …)
* ``community``    — owner communities and communities of heirs (WEG, Eigentümergemeinschaft,
  Erbengemeinschaft): no organisation, no website expected
* ``other``        — the register says "Sonstige" and the name does not tell more
* ``unknown``      — no legal form on the row, in the legal name or in the name

``ORGANISATION`` = private, cooperative, public, foreign. ``legal_form_class_source`` says
where the class comes from: ``legal_form`` (the row's legal form: register field or imprint),
``legal_name`` (ending of the legal name from the imprint / commercial register), ``name``
(ending of the display name). No network, no table besides the merged one.
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from .legalform import _tokens, legal_form_from_name

ORGANISATION = ("private", "cooperative", "public", "foreign")
CLASSES = (*ORGANISATION, "community", "other", "unknown")

_PUBLIC_FORM = re.compile(r"öffentlichen rechts|eigenbetrieb|körperschaft|anstalt öR", re.IGNORECASE)
_FOREIGN_FORMS = {"aps", "sarl", "bv", "b.v.", "i/s", "k.s.", "k/s", "a.s.", "ltd.", "ltd", "n.v.", "nv", "s.r.l.", "s.a.", "kb",
                  "s.r.o.", "s.p.a.", "ab", "oy", "as", "a/s", "llp", "llc", "inc.", "plc", "foreign", "sa", "sas", "s.a.s."}
# name patterns, on the token stream of ``legalform._tokens`` (lowercase, umlauts written out, no punctuation)
_COMMUNITY = re.compile(r"^(bhkw )?weg |wohnungseigentuemer|eigentuemergemeinschaft|erbengemeinschaft|miteigentuemer|"
                        r"bruchteilsgemeinschaft|grundstuecksgemeinschaft|hausgemeinschaft|teileigentuemer")
_PUBLIC_NAME = re.compile(r"^(stadt|gemeinde|markt|marktgemeinde|landkreis|kreisverwaltung|bezirk|amt|verbandsgemeinde|"
                          r"samtgemeinde|freistaat|bundesrepublik|landeshauptstadt|hansestadt|ortsgemeinde) |"
                          r"zweckverband|wasserverband|abwasserverband|\bkommunalunternehmen\b|\bku\b$|\baoer\b|\bkdoer\b|"
                          r"koerperschaft|\banstalt\b|eigenbetrieb|landesbetrieb|staatlich|universitaet|hochschule|"
                          r"\bbistum\b|dioezese|kirchengemeinde|\busag\b")
_FOREIGN_NAME = re.compile(r"\b(aps|sarl|ltd|limited|llp|llc|inc|plc|bv|nv|srl|sro|spa)\b|\bs ?a? ?r ?l\b|"
                           r"\b(as|ab|oy|a s|k s|i s)$|^(k s|i s) ")


def form_class(form: object) -> str | None:
    """Class of a legal-form label as the table carries it; None for an empty or uninformative one."""
    if not isinstance(form, str) or not form.strip():
        return None
    f = form.strip()
    if f == "Sonstige":
        return None
    if _PUBLIC_FORM.search(f):
        return "public"
    if f == "eG":
        return "cooperative"
    if f.lower() in _FOREIGN_FORMS:
        return "foreign"
    return "private"


def name_class(name: object) -> str | None:
    """Class read from a name: a community or public body by its words, else by the legal form in it."""
    toks = _tokens(name)
    if not toks:
        return None
    if _COMMUNITY.search(toks):
        return "community"
    form = legal_form_from_name(name)
    if form and form != "foreign":
        return form_class(form)         # "… ApS & Co. KG" is a German KG with a foreign partner: private
    if re.search(r"\bgdbr\b", toks):    # "Gesellschaft des bürgerlichen Rechts", southern spelling of GbR
        return "private"
    if _PUBLIC_NAME.search(toks):
        return "public"
    if form == "foreign" or _FOREIGN_NAME.search(toks):
        return "foreign"
    return None


def classify(form: object, legal_name: object, name: object) -> tuple[str, str | None]:
    """(class, source) of one row: its legal form, else the legal name, else the name."""
    got = form_class(form)
    if got:
        return got, "legal_form"
    for value, src in ((legal_name, "legal_name"), (name, "name")):
        got = name_class(value)
        if got:
            return got, src
    if isinstance(form, str) and form.strip() == "Sonstige":
        return "other", "legal_form"
    return "unknown", None


def apply(gdf: pd.DataFrame, part: pd.Series | None = None) -> dict[str, int]:
    """Fill ``legal_form_class`` / ``legal_form_class_source`` on the rows of ``part`` (all rows when None)."""
    for c in ("legal_form_class", "legal_form_class_source"):
        if c not in gdf.columns:
            gdf[c] = pd.array([None] * len(gdf), dtype="string")
    idx = gdf.index if part is None else gdf.index[part]
    legal = gdf.loc[idx, "legal_name"] if "legal_name" in gdf.columns else pd.Series(None, index=idx)
    if "hr_name" in gdf.columns:
        legal = legal.where(legal.notna(), gdf.loc[idx, "hr_name"])
    memo: dict[tuple, tuple[str, str | None]] = {}
    cls, src = [], []
    for key in zip(gdf.loc[idx, "legal_form"], legal, gdf.loc[idx, "name"]):
        key = tuple(v if isinstance(v, str) else None for v in key)
        if key not in memo:
            memo[key] = classify(*key)
        cls.append(memo[key][0])
        src.append(memo[key][1])
    gdf.loc[idx, "legal_form_class"] = pd.array(cls, dtype="string")
    gdf.loc[idx, "legal_form_class_source"] = pd.array(src, dtype="string")
    return pd.Series(cls).value_counts().to_dict()


def run(data_root: Path, scope: str, sources: tuple[str, ...] = ("mastr", "abwaerme"), dry_run: bool = False) -> pd.DataFrame:
    import geopandas as gpd

    from .. import export, paths
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    src = gdf["source"].astype("string")
    part = pd.Series("all" in sources, index=gdf.index)      # "all": every named row of the table
    for s in sources:
        part |= src.str.contains(s, regex=False).fillna(False).astype(bool)
    part &= gdf["name"].notna()
    stats = apply(gdf, part)
    print(f"[formclass] {scope} / {','.join(sources)}: {int(part.sum())} rows → {stats}")
    names = gdf.loc[part].drop_duplicates("name")["legal_form_class"].value_counts().to_dict()
    print(f"[formclass] distinct names by class: {names}")
    if dry_run:
        return gdf
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    return gdf


__all__ = ["ORGANISATION", "CLASSES", "form_class", "name_class", "classify", "apply", "run"]
