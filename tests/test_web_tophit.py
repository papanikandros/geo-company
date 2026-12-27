"""Stage 3h: the top search hit as website — which domains count as the company's own."""
from geoextract.web import tophit


def test_label_is_name_needs_the_whole_domain_to_be_name_words():
    assert tophit.label_is_name("ABB Stotz-Kontakt GmbH", "new.abb.com")
    assert tophit.label_is_name("Wüsthof GmbH", "wusthof.de")                    # umlaut spelling folded
    assert tophit.label_is_name("KSM Castings Group GmbH", "ksmcastings.com")
    assert not tophit.label_is_name("AC-Ditter GmbH", "ditter-plastic.de")       # the former owner's site
    assert not tophit.label_is_name("Gritt Hultsch", "hultschiner-soldaten.de")
    assert not tophit.label_is_name("GM-Biogas GmbH & Co KG", "biogas.org")      # a generic word is no name


def test_label_strong_two_name_words_or_the_one_word_name():
    assert tophit.label_strong("Eugen Decker Holzindustrie GmbH & Co. KG", "eugen-decker.de")
    assert tophit.label_strong("MAPEI GmbH", "mapei.com")
    assert not tophit.label_strong("ALPHA Warenhandel GmbH & Co. KG", "alpha.de")


def test_mentions_short_name_letter_for_letter():
    assert tophit.mentions("Standorte\nAC Ditter GmbH, Hausach", "AC-Ditter GmbH")
    assert not tophit.mentions("Ditter Plastic, Haslach", "AC-Ditter GmbH")


def test_settle_place_domains_and_imprints_without_postcode():
    places = {"oberkotzau", "sollstedt"}
    assert tophit.settle("search_title", "oberkotzau.de", True, places) is None        # a town's site names every local project
    assert tophit.settle("name+plz", "sollstedt.de", False, places) == "name+plz"
    assert tophit.settle("name", "parkhotel-sonnenhof.de", False, places) == "site_mention"
    assert tophit.settle("name", "wusthof.de", True, places) == "name"


def test_candidates_drop_frequent_third_parties_and_prefer_the_name_domain():
    res = {"ABB Stotz-Kontakt GmbH Heidelberg": [
        {"url": "https://www.elektronetshop.de/alle-produkte/abb-stotz-kontakt/", "title": "ABB Stotz Kontakt online kaufen", "rank": 1},
        {"url": "https://www.bigdirectory.de/abb-stotz-kontakt-gmbh", "title": "ABB STOTZ-KONTAKT GmbH", "rank": 2},
        {"url": "https://new.abb.com/de/ueber-uns/gesellschaften/abb-stotz-kontakt", "title": "ABB AG – STOTZ-KONTAKT | Gesellschaften",
         "rank": 3}]}
    freq = {"elektronetshop.de": 4, "bigdirectory.de": 900, "abb.com": 300}
    got = tophit.candidates("ABB Stotz-Kontakt GmbH", res, freq)
    assert [c["reg"] for c in got] == ["abb.com", "elektronetshop.de"]           # the directory is gone, the name domain leads
    assert got[0]["label"] and got[0]["title"]
    assert tophit._keep("ABB Stotz-Kontakt GmbH", got[0], [], "https://new.abb.com/") == \
        "https://new.abb.com/de/ueber-uns/gesellschaften/abb-stotz-kontakt"


def test_settle_refuses_a_mere_mention_on_an_unrelated_domain():
    places = {"kolkwitz", "rastow"}
    name = "Windpark Raa-Besenbek Nord GmbH & Co. KG"
    assert tophit.settle("site_mention", "repowermap.org", False, places, name) is None
    assert tophit.settle("site_mention", "gemeinde-kolkwitz.de", False, places, "AGRAR-Genossenschaft Kolkwitz eG") is None   # only the town is shared
    assert tophit.settle("site_mention", "nw-kartonagen.de", False, places, "Nord-West Kartonagen GmbH & Co. KG") == "site_mention"
    assert tophit.settle("site_mention", "repowermap.org", False, places, name, imprint=True) == "site_mention"   # an imprint names the company
    assert tophit.settle("site_mention", "repowermap.org", False, places) == "site_mention"                       # without the name the rule is off
