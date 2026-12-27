"""Legal-form class: which names are organisations, and of which kind."""
import pandas as pd

from geoextract.register import formclass


def test_form_class_from_the_register_label():
    assert formclass.form_class("GmbH & Co. KG") == "private"
    assert formclass.form_class("Einzelunternehmen") == "private"
    assert formclass.form_class("Stiftung des Privatrechts") == "private"
    assert formclass.form_class("eG") == "cooperative"
    assert formclass.form_class("Körperschaft des öffentlichen Rechts") == "public"
    assert formclass.form_class("Stiftung  des öffentlichen Rechts") == "public"
    assert formclass.form_class("Eigenbetrieb") == "public"
    assert formclass.form_class("ApS") == "foreign"
    assert formclass.form_class("I/S") == "foreign"
    assert formclass.form_class("Sonstige") is None          # says nothing: the name decides
    assert formclass.form_class(None) is None


def test_classify_falls_back_to_legal_name_then_name():
    assert formclass.classify(None, "ThyssenKrupp Rasselstein GmbH", "Thyssenkrupp Rasselstein") == ("private", "legal_name")
    assert formclass.classify(None, None, "Profol Greiz GmbH") == ("private", "name")
    assert formclass.classify("GmbH", None, "Solarpark Spremberg") == ("private", "legal_form")
    assert formclass.classify(None, None, "Helios Klinikum Erfurt") == ("unknown", None)


def test_classify_resolves_the_registers_other():
    assert formclass.classify("Sonstige", None, "WEG Luxemburger Allee 1-3")[0] == "community"
    assert formclass.classify("Sonstige", None, "Erbengemeinschaft Rössle Fickler")[0] == "community"
    assert formclass.classify("Sonstige", None, "Abwasserzweckverband Schwarzbachtal")[0] == "public"
    assert formclass.classify("Sonstige", None, "Stadt Sarstedt")[0] == "public"
    assert formclass.classify("Sonstige", None, "K/S Vindinvest 26")[0] == "foreign"
    assert formclass.classify("Sonstige", None, "Sky (Straubing) Propco S.à r.l.")[0] == "foreign"
    assert formclass.classify("Sonstige", None, "EDEKA Nordwest Stiftung ＆ Co. KG")[0] == "private"
    assert formclass.classify("Sonstige", None, "WIND INVESTMENT ApS ＆ Co. Erste Wind KG")[0] == "private"   # a German KG
    assert formclass.classify("Sonstige", None, "Clemens Olliges Ökostrom") == ("other", "legal_form")


def test_apply_writes_both_columns_on_the_part_only():
    df = pd.DataFrame({"name": ["A GmbH", "WEG Musterweg 1", "Bäckerei"], "legal_form": [None, "Sonstige", None],
                       "legal_name": [None, None, None]})
    formclass.apply(df, pd.Series([True, True, False]))
    assert df["legal_form_class"].tolist()[:2] == ["private", "community"]
    assert pd.isna(df["legal_form_class"].iloc[2])
    assert df["legal_form_class_source"].tolist()[:2] == ["name", "name"]
