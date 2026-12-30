"""Imprint names another entity: the domain or a sister row carries the name; a portal does not."""
from geoextract.web import kin


def test_domain_carries_the_name():
    assert kin.decide("Nord-West Kartonagen", "nw-kartonagen.de", []) == "label"
    assert kin.decide("Fahrschule Mitte", "kind.com", []) is None


def test_sister_rows_share_a_name_word():
    baths = [kin.name_words("Hallenbad Vegesack"), kin.name_words("Freibad Blumenthal")]
    assert kin.decide("Hallenbad Tenever", "bremer-baeder.de", baths) == "kin"


def test_portal_rows_share_nothing():
    hearing = [kin.name_words("KIND Hörgeräte")] * 17
    assert kin.decide("Fahrschule Mitte", "kind.com", hearing) is None
    # "Apotheke" is a generic word: pharmacies on a portal are not sisters
    others = [kin.name_words("Löwen Apotheke"), kin.name_words("Hirsch Apotheke")]
    assert kin.decide("Einhorn Humboldt Apotheke", "apotheken.de", others) is None
