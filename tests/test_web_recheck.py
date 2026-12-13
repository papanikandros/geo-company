"""Stage 1b: the tolerant whole-name comparison of the second imprint pass."""
from geoextract.web import recheck


def _rec(text):
    return {"status": "ok", "text": text}


def test_soft_name_spacing_and_typos():
    assert recheck.soft_name(_rec("Impressum\nHIH Holzindustrie Hagenow GmbH\n19230 Hagenow"), "HIHHolzindustrie Hagenow GmbH")
    assert recheck.soft_name(_rec("Dobler Metallbau GmbH\nHansastraße 15"), "Dobler Matallbau GmbH")        # one wrong letter
    assert recheck.soft_name(_rec("Stadtwerk am See GmbH & Co. KG\n88045 Friedrichshafen"), "Stadtwerk am See GmbH & Co.KG")
    assert not recheck.soft_name(_rec("Anumar GmbH\nIngolstadt"), "Anumar Solarpark Schnabelwaid GmbH & Co. KG")
    assert not recheck.soft_name(_rec("Wolf GmbH"), "Wolf")                                                # one short word proves nothing


def test_soft_name_numbered_series_needs_its_number():
    text = "Mando GmbH & Co KG\nMando Solarkraftwerke Nr. 7 GmbH & Co. KG\n99102 Erfurt"
    assert recheck.soft_name(_rec(text), "Mando Solarkraftwerke Nr. 7 GmbH & Co. KG")
    assert not recheck.soft_name(_rec(text), "Mando Solarkraftwerke Nr. 6 GmbH & Co. KG")


def test_is_imprint_needs_marker_and_postcode():
    assert recheck._is_imprint("Angaben gemäß § 5 TMG\nMuster GmbH\nHauptstraße 1\n28195 Bremen\n" + "x" * 200)
    assert not recheck._is_imprint("Seite nicht gefunden " * 30)


def test_archive_captures_newest_imprint_page_within_three_years():
    rows = [["timestamp", "original"],
            ["20260115120000", "https://example.de/impressum"],
            ["20260713120000", "https://example.de/impressum/"],        # same page, newer
            ["20260101120000", "https://example.de/produkte"],           # no imprint path
            ["20260101120000", "https://example.de/impressum.pdf"],      # not a page
            ["20190101120000", "https://example.de/de/imprint"]]         # too old
    got = recheck.archive_captures(rows, today="2026-12-11")
    assert got == [("20260713120000", "https://example.de/impressum/")]
