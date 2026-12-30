"""Presumed-no-website rule for private persons in the industrial-emissions register."""
import pandas as pd

from geoextract.web import settle


def test_person_name_forms():
    first = {"Bernd", "Hubert", "Christian"}
    assert settle.person_name("Wigger, Bernhard", first)
    assert settle.person_name("Austing, gr. Werner", first)
    assert settle.person_name("Bernd Greiwing", first)
    assert settle.person_name("Wessel Hubert", first)
    assert settle.person_name("Austing gr. Christian", first)
    assert not settle.person_name("Markus Moser", first)                      # no known first name
    assert not settle.person_name("Geflügelhof Reinhard Vennefrohne", first)
    assert not settle.person_name("Schweinemastanlage Kröger", first)
    assert not settle.person_name("Deponie Gosberg", first)
    assert not settle.person_name("Sauder Eiervermarktung", first)
    assert not settle.person_name("Meier, Hubert GbR", first)
    assert not settle.person_name("3M Werk Hilden", first)


def test_plan_ied_person_needs_livestock_no_form_no_site():
    rows = [
        ("Wigger, Bernhard", "ied", "6.6(b)", None, None, "unknown"),
        ("Thien, Bernhard", "ied", "6.6(a)", None, None, "unknown"),
        ("Bernhard Sudhoff", "ied", "6.6(a)", None, None, None),               # first name learned from the two above
        ("Plate, Maik", "ied", "6.6(a)", "https://plate.example", None, "unknown"),   # has a site
        ("Ameln, Ewald", "ied+mastr", "5.4", None, None, "unknown"),            # not livestock
        ("Kuiter, Gerfried", "ied", "6.6(a)", None, None, "private"),           # a legal form is known
        ("Schweinemastanlage Camin", "ied", "6.6(b)", None, None, "unknown"),   # a plant name
        ("Helmig, Heinrich", "mastr", "6.6(b)", None, None, "unknown"),         # not in the register
    ]
    gdf = pd.DataFrame(rows, columns=["name", "source", "ied_activity", "website", "website_absent", "legal_form_class"])
    assert settle.plan_ied_person(gdf) == {"Wigger, Bernhard", "Thien, Bernhard", "Bernhard Sudhoff"}
