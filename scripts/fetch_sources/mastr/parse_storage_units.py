"""B5 follow-up (2026-09-07): parse the plant-level storage table (AnlagenStromSpeicher →
open-mastr data item "storage_units") that the 2026-08-27 selection did not include.
Date-pinned to the kept zip so open-mastr never downloads (golden rule 3)."""
from pathlib import Path
from sqlalchemy import create_engine
from open_mastr import Mastr

zip_path = Path.home() / ".open-MaStR/data/xml_download/Gesamtdatenexport_20260827.zip"
assert zip_path.exists(), f"{zip_path} missing — do NOT run, open-mastr would download"
engine = create_engine("sqlite:///" + __import__("os").path.abspath("data/raw/mastr/mastr.db"))
Mastr(engine=engine).download(method="bulk", date="20260827", data=["storage_units"])
print("[done] storage_units parsed")
