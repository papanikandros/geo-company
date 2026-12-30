"""carry.py: website results of an earlier merged table on a rebuilt one."""
import pandas as pd

from geoextract import carry

COLS = ["id", "name", "address_postcode", "member_ids", "website", "website_host", "website_source", "website_verified",
        "website_relation", "website_absent", "website_candidate", "legal_name", "legal_form", "imp_url"]


def _frame(rows):
    df = pd.DataFrame(rows, columns=COLS)
    return df.astype({c: "string" for c in COLS})


def _old():
    return _frame([
        # id, name, plz, members, site, host, source, verdict, relation, absent, candidate, legal name, form, imprint
        ("osm_node/1", "Muster Maschinenbau GmbH", "28195", None, "https://muster.de", "muster.de", "search", "name+plz", "own", None, None, "Muster Maschinenbau GmbH", "GmbH", "https://muster.de/impressum"),
        ("osm_node/2", "Alte Mühle KG", "28199", "osm_node/2|mastr_X", "https://alte-muehle.de", "alte-muehle.de", "llm_judge", "llm_judged", "own", None, None, None, None, None),
        ("ovt_9", "Windpark Nord GmbH & Co. KG", "26789", None, "https://manager.de", "manager.de", "seat_link", None, "group", None, None, None, None, None),
        ("osm_node/4", "Bäckerei Kunz", "28203", None, "https://kunz-alt.de", "kunz-alt.de", "extract", "no_impressum", None, None, None, None, None, None),
        ("osm_node/5", "Peter Meier GbR", "27568", None, None, None, None, None, None, "presumed_private", "https://meier-hof.de", None, None, None),
        ("osm_node/6", "Schlosserei Voss", "28205", None, "https://voss.de", "voss.de", "guess", "name", "own", None, None, None, None, None),
        ("osm_node/7", "Verschwunden AG", "28207", None, "https://weg.de", "weg.de", "email", "name", "own", None, None, None, None, None),
        ("osm_node/8", "Ohne Ergebnis GmbH", "28209", None, "https://tag.de", "tag.de", "extract", None, None, None, None, None, None, None),
    ])


def _new():
    e = [None] * 10
    return _frame([
        ("osm_node/1", "Muster Maschinenbau GmbH", "28195", None, "https://muster-neu.de", "muster-neu.de", "extract", None, *e[:6]),
        ("mastr_X", "Alte Mühle KG", "28199", "mastr_X|osm_way/77", *e),                       # the leading record changed
        ("ovt_10", "Windpark Nord GmbH & Co. KG", "26789", None, *e),                           # a new id, same name + postcode
        ("osm_node/4", "Bäckerei Kunz", "28203", None, "https://kunz.de", "kunz.de", "extract", None, *e[:6]),
        ("osm_node/50", "Peter Meier GbR", "27570", None, *e),                                  # only the name is left, unique
        ("osm_node/6", "Eiscafé Venezia", "28205", None, *e),                                   # the object is another company now
        ("osm_node/8", "Ohne Ergebnis GmbH", "28209", None, "https://tag.de", "tag.de", "extract", None, *e[:6]),
    ])


def test_pairs_follow_id_member_name_and_refuse_a_renamed_object():
    old, new = _old(), _new()
    pr = carry.pairs(old, new)
    got = {new.at[n, "id"]: (old.at[o, "id"], r) for n, o, r in zip(pr["new"], pr["old"], pr["rule"])}
    assert got == {"osm_node/1": ("osm_node/1", "id"), "mastr_X": ("osm_node/2", "member"), "ovt_10": ("ovt_9", "name+postcode"),
                   "osm_node/4": ("osm_node/4", "id"), "osm_node/50": ("osm_node/5", "name")}
    # "Schlosserei Voss" (object renamed), "Verschwunden AG" (gone) find no row; a row without a result is no subject


def test_apply_keeps_settled_sites_and_loses_none():
    old, new = _old(), _new()
    stats = carry.apply(new, old, carry.pairs(old, new))
    n = new.set_index("id")
    # a verified site wins over the site of the new extract, which becomes the candidate
    assert n.at["osm_node/1", "website"] == "https://muster.de" and n.at["osm_node/1", "website_verified"] == "name+plz"
    assert n.at["osm_node/1", "website_candidate"] == "https://muster-neu.de"
    assert n.at["osm_node/1", "imp_url"] == "https://muster.de/impressum" and n.at["osm_node/1", "legal_form"] == "GmbH"
    assert n.at["mastr_X", "website_verified"] == "llm_judged" and n.at["mastr_X", "website_source"] == "llm_judge"
    assert n.at["ovt_10", "website_relation"] == "group" and n.at["ovt_10", "website"] == "https://manager.de"
    # an unsettled old site does not replace the new one — it is kept as the candidate
    assert n.at["osm_node/4", "website"] == "https://kunz.de" and pd.isna(n.at["osm_node/4", "website_verified"])
    assert n.at["osm_node/4", "website_candidate"] == "https://kunz-alt.de"
    assert n.at["osm_node/50", "website_absent"] == "presumed_private" and n.at["osm_node/50", "website_candidate"] == "https://meier-hof.de"
    assert pd.isna(n.at["osm_node/6", "website"])                      # nothing from the company that was there before
    assert n.at["osm_node/8", "website"] == "https://tag.de"
    assert stats["settled_kept"] == 3 and stats["new_site_to_candidate"] == 1 and stats["old_site_to_candidate"] == 1
    again = new.copy()
    carry.apply(again, old, carry.pairs(old, again))                   # idempotent
    pd.testing.assert_frame_equal(again, new)
