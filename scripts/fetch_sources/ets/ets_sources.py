"""Write source/SOURCES.md from source/_manifest.tsv. Run with cwd = data/raw/ets."""
import csv

EC = ('European Commission legal notice (https://commission.europa.eu/legal-notice_en, read 2026-12-28): "Unless otherwise indicated '
      '(e.g. in individual copyright notices), content owned by the EU on this website is licensed under the Creative Commons '
      'Attribution 4.0 International (CC BY 4.0) licence. This means that reuse is allowed, provided appropriate credit is given '
      'and changes are indicated."')
UR = ("Listed in the download catalogue of the Union Registry public website of the European Commission "
      "(https://union-registry-data.ec.europa.eu/api/data-download). No licence text stands next to the files; the site is a "
      "Commission site, so the general Commission legal notice is assumed to apply (not confirmed on the site itself): " + EC)
DE = ("No reuse licence is stated in the PDF or in the imprint of dehst.de (https://www.dehst.de/DE/Service/Impressum/impressum_node.html, "
      "section 'Urheber- und Kennzeichenrecht', read 2026-12-28). Publisher: Deutsche Emissionshandelsstelle (DEHSt) im Umweltbundesamt, "
      "'Emissionshandelspflichtige Anlagen in Deutschland 2025', Stand Juli 2026.")
NOTE = {
    "policy_ets_registry_operators_ets_en.xlsx": ("List of operators in the EU ETS (all countries; account holder, registration number, LEI, permit, contact address)", EC),
    "compliance_2025_code_en.xlsx": ("Compliance data for 2025 (all countries)", EC),
    "verified_emissions_2025_en.xlsx": ("Verified emissions and allocations 2008-2025, wide format (all countries); extraction date 2026-04-01", EC),
    "stationary_installations_union_registryr.xls": ("List of stationary installations in the Union Registry (phase 2 list; old .xls, not parsed: no xlrd in the project)", EC),
    "compliance_2012_en.xlsx": ("Cumulative compliance data 2008-2012", EC),
    "verified_emissions_2012_en.xls": ("Verified emissions 2008-2012 (old .xls, not parsed)", EC),
    "de_en.zip": ("Five PDF Commission decisions (2009-2011) on the German national allocation table, phase 2", EC),
    "dehst_anlagenliste_2025.pdf": ("German installation list 2025 (1 817 installations)", DE),
    "accounts_daily.csv.gz": ("Union Registry daily extract: accounts (all countries), snapshot 2026-12-23", UR),
    "operators_daily.csv.gz": ("Union Registry daily extract: operators / installations with address, permit, account holder (all countries), snapshot 2026-12-23", UR),
    "operators_yearly_activity_daily.csv.gz": ("Union Registry daily extract: per installation and year verified emissions, allocation, surrendered units (all countries), snapshot 2026-12-23", UR),
}
with open("source/_manifest.tsv", encoding="utf-8") as f:
    rows = list(csv.reader(f, delimiter="\t"))
out = ["# EU ETS source files (EU Emissions Trading System)", "",
       "Original files, unchanged. Fetched with User-Agent `Mozilla/5.0 (compatible; research-fetch/1.0)`.",
       "Landing pages: https://climate.ec.europa.eu/eu-action/carbon-markets/eu-emissions-trading-system-eu-ets/union-registry_en ,",
       "https://union-registry-data.ec.europa.eu/ (data download), https://www.dehst.de (Anlagenlisten).", ""]
total = 0
for name, url, date, size, sha, lm in rows:
    what, lic = NOTE[name]
    total += int(size)
    out += [f"## {name}", "", f"- Content: {what}", f"- Address: {url}", f"- Downloaded: {date}", f"- Size: {size} bytes",
            f"- Server date (Last-Modified): {lm or 'not given'}", f"- SHA-256: {sha}", f"- Licence as stated: {lic}", ""]
out += [f"Total: {len(rows)} files, {total} bytes.", "",
        "Derived tables one folder up: `installations_DE.csv`, `emissions_DE.csv` (from the three daily extracts, compliance 2025 and the",
        "DEHSt list), `dehst_2025.csv` (DEHSt PDF read with the system tool `pdftotext -tsv`, word positions mapped to columns).", ""]
open("source/SOURCES.md", "w", encoding="utf-8").write("\n".join(out))
print(len(rows), total)
