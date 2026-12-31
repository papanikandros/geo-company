"""Row kind: organisation / object / unclear (no network)."""
import pandas as pd

from geoextract.register import entitykind


def test_classify_rules():
    rows = [
        # name, source, business_type, business_subtype, legal_form_class, hr_id → kind, decided by
        ("Ristorante Adria", "overture", "amenity", "restaurant", "unknown", None, "organisation", "category"),
        (None, "osm", "power", "substation", None, None, "object", "category"),
        ("Umspannwerk Nord", "osm", "power", "substation", "unknown", None, "object", "category"),
        ("Netz GmbH Umspannwerk", "osm", "power", "substation", "private", None, "organisation", "legal_form"),
        ("Solarpark X", "mastr+osm", "power", "generator", "unknown", None, "organisation", "dataset"),
        ("Alte Mühle", "overture", "amenity", "landmark_and_historical_building", "unknown", "hr2022_1", "organisation", "register"),
        (None, "osm", "amenity", "recycling", None, None, "object", "category"),
        ("Wertstoffhof Süd", "osm", "amenity", "recycling", "unknown", None, "unclear", "category"),
        ("Ferienwohnung Meerblick", "overture", "amenity", "holiday_rental_home", "unknown", None, "unclear", "category"),
        ("Daniel Ennever Rechtsanwalt", "overture", None, None, "unknown", None, "organisation", "category"),
        ("Rosenberg 2 Whg 29 1OG", "overture", None, None, "unknown", None, "unclear", "category"),
        ("Solarpark Gefell", "osm", "power", "plant", "unknown", None, "object", "category"),
        ("Bema Biogas GmbH", "osm", "power", "plant", "private", None, "organisation", "legal_form"),
        ("Heizkraftwerk Nord", "osm+overture", "power", "plant", "unknown", None, "organisation", "category"),
        ("St. Marien", "overture", "amenity", "church_cathedral", "unknown", None, "organisation", "category"),
        ("WEG Hauptstr. 1", "osm", "office", "company", "community", None, "organisation", "category"),
    ]
    df = pd.DataFrame(rows, columns=["name", "source", "business_type", "business_subtype", "legal_form_class", "hr_id", "kind", "why"])
    kind, why = entitykind.classify(df)
    assert kind.tolist() == df["kind"].tolist()
    assert why.tolist() == df["why"].tolist()
    stats = entitykind.apply(df)
    assert sum(stats.values()) == len(df)
    assert set(df["entity_kind"]) <= set(entitykind.KINDS)


def test_works_without_optional_columns():
    df = pd.DataFrame({"name": ["A", None], "source": ["osm", "osm"], "business_type": ["shop", "man_made"],
                       "business_subtype": ["bakery", "silo"]})
    kind, _ = entitykind.classify(df)
    assert kind.tolist() == ["organisation", "object"]
