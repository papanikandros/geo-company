"""Stage 3g (targeted website hunt): candidate guesses, the imprint-text pick, the verdict."""
from geoextract.web import hunt, impressum, search


def _rec(host, text, legal=None, status="ok"):
    return {"host": host, "status": status, "text": text, "imp_legal_name": legal, "imp_plz": None,
            "tokens": impressum.text_tokens(text or ""), "postcodes": impressum.text_postcodes(text or "")}


def test_guesses_cover_spellings_endings_and_first_word():
    g = hunt.guesses("Müller Fensterbau GmbH", None, "Rosenheim")
    assert "muellerfensterbau.de" in g and "mueller-fensterbau.de" in g
    assert "mullerfensterbau.de" in g                      # the other umlaut spelling
    assert "muellerfensterbau.eu" in g and "muellerfensterbau-gmbh.de" in g
    g = hunt.guesses("Schondelmaier Presswerk GmbH", None, "Gutach")
    assert "schondelmaier.de" in g and "schondelmaier-gutach.de" in g
    assert hunt.guesses("AB GmbH") == []                   # nothing to guess from


def test_guesses_use_the_register_name_too():
    g = hunt.guesses("Hof Ibach", "Simon Ibach Landwirtschaft GbR", None)
    assert "hofibach.de" in g and "simon-ibach-landwirtschaft.de" in g


def test_judge_lifts_whole_name_and_checks_postcode():
    rec = _rec("manager.de", "Impressum\nManager AG\nWindpark Hohenlochen GmbH & Co. KG\n77756 Hausach")
    v, ok = hunt.judge(rec, "Windpark Hohenlochen GmbH & Co. KG", "77756", "manager.de", False, {})
    assert (v, ok) == ("name+plz", True)
    v, ok = hunt.judge(rec, "Windpark Anderswo GmbH & Co. KG", "10115", "manager.de", False, {})
    assert not ok
    assert hunt.judge(_rec("x.de", None, status="blocked"), "Windpark Hohenlochen", "77756", "x.de", False, {}) == ("blocked", False)


def test_strength_of_a_name_only_match():
    us = _rec("infiniteenergysolutions.net", "Call Infinite Energy Solutions, Inc. today! Austin 78701", "Infinite Energy Solutions, Inc.")
    assert hunt.strength(us, "INFINITE Energy Solutions GmbH", "Sonnenstein", us["host"]) == 0
    dealer = _rec("canon-giessen.de", "Canon Giessen GmbH\n35390 Gießen\nPartner der Canon Deutschland GmbH", "Canon Giessen GmbH")
    assert hunt.strength(dealer, "Canon Deutschland GmbH", "Krefeld", dealer["host"]) == 0
    town = _rec("suffel.com", "Suffel Fördertechnik\n63741 Aschaffenburg, Niederlassung Hofheim")
    assert hunt.strength(town, "Suffel Fördertechnik", "Hofheim", town["host"]) == 2
    listed = _rec("manager.de", "Manager AG\nWindpark Asch GmbH & Co. KG\n95695 Mähring")
    assert hunt.strength(listed, "Windpark Asch GmbH ＆ Co.KG", "Tirschenreuth", listed["host"]) == 1
    assert hunt.strength(listed, "Klaus Mayr PV", "Bleicherode", listed["host"]) == 0


def test_pick_text_own_group_and_ambiguous():
    name = "Windpark Hohenlochen GmbH & Co. KG"
    own = ("windpark-hohenlochen.de", "name", _rec("windpark-hohenlochen.de", "x", name))
    mgr = ("das-gruene-emissionshaus.de", "name", _rec("das-gruene-emissionshaus.de", "x", "Emissionshaus GmbH"))
    other = ("kommunalpartner.de", "name", _rec("kommunalpartner.de", "x", "KommunalPartner GmbH"))
    assert hunt._pick_text([own, mgr], name)[3] == "own"
    assert hunt._pick_text([mgr], name)[0::3] == ("das-gruene-emissionshaus.de", "group")
    assert hunt._pick_text([mgr, other], name) is None     # two domains name it: whose site?
    # a company that is no project company is not handed to a site that merely mentions it
    assert hunt._pick_text([("krausse-gmbh.de", "name", _rec("krausse-gmbh.de", "x", "Krausse GmbH"))], "DPD Deutschland GmbH") is None
    plz = ("thees.com", "name+plz", _rec("thees.com", "x", "Thees Kunststoffverarbeitung GmbH"))
    assert hunt._pick_text([plz], "Thees Mobile GmbH")[3] == "own"         # the label carries the name
    ref = ("tischlereikammann.de", "name+plz", _rec("tischlereikammann.de", "x", "Heinz Kammann Tischlerei GmbH"))
    assert hunt._pick_text([ref], "Landschaftliche Brandkasse Hannover") is None   # a mention, even with the postcode


def test_search_group_label_and_foreign_hosts():
    places: set[str] = set()
    assert search.group_label("oellrich-gruppe.de", "Oellrich & Ditko GbR", places)
    assert search.group_label("wienerberger.de", "Wienerberger GmbH - Werk Eisenberg", places)
    assert not search.group_label("forstbetrieb-lober.de", "Forstbetrieb Alois Probst", places)
    assert not search.group_label("naturstrom.de", "Naturstrom Reichart", places)
    assert search.foreign("ruehl-metallbau.at") and not search.foreign("ruehl-metallbau.de")
