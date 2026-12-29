"""B5 step 1: open-mastr bulk download — final user-approved selection (2026-08-27)."""
from sqlalchemy import create_engine
from open_mastr import Mastr

engine = create_engine("sqlite:///" + __import__("os").path.abspath("data/raw/mastr/mastr.db"))
db = Mastr(engine=engine)
db.download(
    method="bulk",
    date="20260827",
    data=["wind", "solar", "biomass", "hydro", "gsgk", "combustion", "nuclear",
          "storage", "gas", "electricity_consumer", "location", "market", "grid"],
)
print("[done] bulk download + parse complete")
