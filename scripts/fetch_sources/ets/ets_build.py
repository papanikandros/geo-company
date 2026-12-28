"""Build installations_DE.csv and emissions_DE.csv from the Union Registry daily extracts (+ DEHSt join).
Run with cwd = data/raw/ets."""
import pandas as pd
import openpyxl

pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 60)
pd.set_option("display.max_colwidth", 45)
S = "source/"
OPS, YEARLY, ACC = "operators_daily.csv.gz", "operators_yearly_activity_daily.csv.gz", "accounts_daily.csv.gz"

ops = pd.read_csv(S + OPS, dtype=str)
ops = ops[ops["REGISTRY_CODE"] == "DE"].copy()
print("operators DE", len(ops), "distinct ids", ops["INSTALLATION_IDENTIFIER"].nunique())
print(ops["ACTIVITY_TYPE"].value_counts().head(45).to_string())

act = ops["ACTIVITY_TYPE_CODE"].astype(int)
ops["entity_kind"] = "stationary_installation"
ops.loc[act == 10, "entity_kind"] = "aircraft_operator"
ops.loc[ops["ACTIVITY_TYPE"].str.startswith("Maritime"), "entity_kind"] = "maritime_operator"
ops.loc[ops["ACTIVITY_TYPE"].str.startswith("Release of fuels"), "entity_kind"] = "ets2_regulated_entity"
print(ops.groupby("entity_kind")["ACTIVITY_TYPE_CODE"].agg(lambda s: sorted(set(s.astype(int)))).to_dict())
print(ops["entity_kind"].value_counts().to_dict())

acc = pd.read_csv(S + ACC, dtype=str)
acc = acc[acc["REGISTRY_CODE"] == "DE"][["ACCOUNT_IDENTIFIER", "ACCOUNT_NAME", "FULL_TYPE", "OPEN_DATE", "END_OF_VALIDITY_DATE", "IS_CLOSURE_PENDING"]]
acc = acc.rename(columns={"ACCOUNT_NAME": "ACCOUNT_NAME", "FULL_TYPE": "ACCOUNT_FULL_TYPE", "OPEN_DATE": "ACCOUNT_OPEN_DATE",
                          "END_OF_VALIDITY_DATE": "ACCOUNT_END_OF_VALIDITY_DATE", "IS_CLOSURE_PENDING": "ACCOUNT_IS_CLOSURE_PENDING"})
print("accounts DE", len(acc), "dup ids", acc["ACCOUNT_IDENTIFIER"].duplicated().sum())
inst = ops.merge(acc.drop_duplicates("ACCOUNT_IDENTIFIER"), on="ACCOUNT_IDENTIFIER", how="left")
print("with account row", inst["ACCOUNT_NAME"].notna().sum())

# compliance 2025 (spreadsheet): compliance code of the latest year
wb = openpyxl.load_workbook(S + "compliance_2025_code_en.xlsx", read_only=True, data_only=True)
rows = list(wb["Export Worksheet"].iter_rows(values_only=True))
hi = next(i for i, r in enumerate(rows) if r and "REGISTRY_CODE" in [str(c) for c in r])
hdr = [str(c) for c in rows[hi]]
comp = pd.DataFrame([r for r in rows[hi + 1:] if r and r[hdr.index("REGISTRY_CODE")] == "DE"], columns=hdr).astype(str)
comp = comp[["INSTALLATION_IDENTIFIER", "COMPLIANCE_CODE", "COMPLIANCE_STATUS_LATEST_YEAR", "ACCOUNT_CLOSURE"]]
comp.columns = ["INSTALLATION_IDENTIFIER", "COMPLIANCE_CODE_LATEST", "COMPLIANCE_STATUS_LATEST_YEAR", "ACCOUNT_CLOSURE"]
print("compliance DE rows", len(comp), "dups", comp["INSTALLATION_IDENTIFIER"].duplicated().sum())
inst = inst.merge(comp.drop_duplicates("INSTALLATION_IDENTIFIER"), on="INSTALLATION_IDENTIFIER", how="left")

# DEHSt list 2025
d = pd.read_csv("dehst_2025.csv", dtype=str)
dj = d[d["anlagen_id_unionsregister"].notna()]
print("dehst rows", len(d), "with registry id", len(dj), "dup ids", dj["anlagen_id_unionsregister"].duplicated().sum())
dj = dj[["anlagen_id_unionsregister", "anlagen_nummer_dehst", "betreiber", "anlagenname", "bundesland", "plz", "standort",
         "kleinemittent_oder_neuer_anwendungsbereich_2024", "taetigkeit_nr", "haupttaetigkeit_tehg"]]
dj.columns = ["INSTALLATION_IDENTIFIER", "dehst_anlagen_nummer", "dehst_betreiber", "dehst_anlagenname", "dehst_bundesland",
              "dehst_plz", "dehst_standort", "dehst_kleinemittent_oder_neuer_anwendungsbereich_2024", "dehst_taetigkeit_nr",
              "dehst_haupttaetigkeit_tehg"]
inst = inst.merge(dj, on="INSTALLATION_IDENTIFIER", how="left")
# DEHSt rows without a registry id: join through the permit id (= DEHSt file number)
noid = d[d["anlagen_id_unionsregister"].isna()]
permit_hits = inst[inst["PERMIT_IDENTIFIER"].isin(noid["anlagen_nummer_dehst"]) & inst["dehst_anlagen_nummer"].isna()]
print("dehst rows without registry id", len(noid), "-> found through PERMIT_IDENTIFIER", len(permit_hits))
same_permit = inst[inst["dehst_anlagen_nummer"].notna()]
print("permit id == dehst number among id-joined rows", (same_permit["PERMIT_IDENTIFIER"] == same_permit["dehst_anlagen_nummer"]).sum(), "of", len(same_permit))
if len(permit_hits):
    nj = noid.set_index("anlagen_nummer_dehst")
    mp = {"dehst_betreiber": "betreiber", "dehst_anlagenname": "anlagenname", "dehst_bundesland": "bundesland", "dehst_plz": "plz",
          "dehst_standort": "standort", "dehst_kleinemittent_oder_neuer_anwendungsbereich_2024": "kleinemittent_oder_neuer_anwendungsbereich_2024",
          "dehst_taetigkeit_nr": "taetigkeit_nr", "dehst_haupttaetigkeit_tehg": "haupttaetigkeit_tehg"}
    for i in permit_hits.index:
        pn = inst.at[i, "PERMIT_IDENTIFIER"]
        inst.at[i, "dehst_anlagen_nummer"] = pn
        for k, v in mp.items():
            inst.at[i, k] = nj.at[pn, v]
inst["in_dehst_list_2025"] = inst["dehst_anlagen_nummer"].notna().map({True: "yes", False: "no"})
print("dehst joined", (inst["in_dehst_list_2025"] == "yes").sum(), "dehst ids not in registry extract",
      len(set(dj["INSTALLATION_IDENTIFIER"]) - set(inst["INSTALLATION_IDENTIFIER"])))
m = inst[inst["in_dehst_list_2025"] == "yes"]
print("postcode agreement registry POSTAL_CODE vs dehst_plz:", (m["POSTAL_CODE"].str.strip() == m["dehst_plz"]).sum(), "of", len(m),
      "| holder postcode vs dehst_plz:", (m["ACCOUNT_HOLDER_POSTAL_CODE"].str.strip() == m["dehst_plz"]).sum())
inst["source_file"] = OPS + "; " + ACC + "; compliance_2025_code_en.xlsx; dehst_anlagenliste_2025.pdf"
inst = inst.sort_values(["entity_kind", "INSTALLATION_IDENTIFIER"], key=lambda s: s if s.name == "entity_kind" else s.astype(int))
inst.to_csv("installations_DE.csv", index=False)
print("installations_DE.csv rows", len(inst), "cols", len(inst.columns))


def filled(s):
    s = s.fillna("").str.strip()
    return int((~s.isin(["", "0", "-", "Not Applicable", "N/A", "n/a", "NA"])).sum())


for kind, g in [("ALL", inst)] + list(inst.groupby("entity_kind")):
    print(kind, len(g), {c: filled(g[c]) for c in ["ADDRESS1", "POSTAL_CODE", "CITY", "EPER_IDENTIFICATION", "ACCOUNT_HOLDER_NAME",
                                                    "ACCOUNT_HOLDER_COMPANY_REGISTRATION_NUMBER", "ACCOUNT_HOLDER_LEI", "PERMIT_IDENTIFIER"]})
print("EPER examples", inst["EPER_IDENTIFICATION"].dropna().value_counts().head(8).to_dict())

# ---- emissions, long format
y = pd.read_csv(S + YEARLY, dtype=str)
y = y[y["REGISTRY_CODE"] == "DE"].copy()
print("yearly DE rows", len(y), "years", y["PERIOD_YEAR"].min(), y["PERIOD_YEAR"].max(), "EXCLUDED", y["EXCLUDED"].value_counts().to_dict())
valcols = ["VERIFIED_EMISSIONS", "CH_VERIFIED_EMISSIONS", "ALLOCATION", "ALLOCATION_RES", "ALLOCATION_TRA", "CH_ALLOCATION",
           "SURR_EUA", "SURR_EUAA", "SURR_CHU", "SURR_CHUA", "SURR_ERU_FROM_AAU", "SURR_FORMER_EUA", "SURR_CER", "SURR_ALLOWANCE_CP0", "SURR_ALL"]
for c in valcols:
    bad = y[c].dropna()
    bad = bad[~bad.str.fullmatch(r"-?\d+(\.0+)?")]
    if len(bad):
        print("non-integer values in", c, bad.value_counts().head(5).to_dict())
keep = y[valcols].notna().any(axis=1) | (y["EXCLUDED"] != "NO") | (y["CH_EXCLUDED"] != "NO")
e = y[keep].copy()
num = e[["ALLOCATION", "ALLOCATION_RES", "ALLOCATION_TRA"]].apply(pd.to_numeric, errors="coerce")
tot = num.sum(axis=1, min_count=1)
e["allocation_total"] = tot.map(lambda v: "" if pd.isna(v) else str(int(v)))
e = e.merge(inst[["INSTALLATION_IDENTIFIER", "entity_kind"]], on="INSTALLATION_IDENTIFIER", how="left")
e = e.rename(columns={"INSTALLATION_IDENTIFIER": "installation_id", "PERIOD_YEAR": "year",
                      "VERIFIED_EMISSIONS": "verified_emissions_tco2e", "ALLOCATION": "free_allocation",
                      "ALLOCATION_RES": "allocation_new_entrants_reserve", "ALLOCATION_TRA": "allocation_transitional_art10c",
                      "SURR_ALL": "surrendered_units_total"})
order = ["installation_id", "REGISTRY_CODE", "INSTALLATION_NAME", "entity_kind", "year", "verified_emissions_tco2e", "free_allocation",
         "allocation_new_entrants_reserve", "allocation_transitional_art10c", "allocation_total", "surrendered_units_total",
         "SURR_EUA", "SURR_EUAA", "SURR_FORMER_EUA", "SURR_ALLOWANCE_CP0", "SURR_CER", "SURR_ERU_FROM_AAU", "SURR_CHU", "SURR_CHUA",
         "CH_VERIFIED_EMISSIONS", "CH_ALLOCATION", "EXCLUDED", "CH_EXCLUDED", "SNAPSHOT_DATE"]
e = e[order]
e["source_file"] = YEARLY
e = e.sort_values(["installation_id", "year"], key=lambda s: s.astype(int))
e.to_csv("emissions_DE.csv", index=False)
print("emissions_DE.csv rows", len(e), "installations", e["installation_id"].nunique())
ve = e[e["verified_emissions_tco2e"].notna()]
print("verified-emission rows", len(ve), "years", ve["year"].min(), ve["year"].max(),
      "| allocation rows", e["free_allocation"].notna().sum(), "years", e[e["free_allocation"].notna()]["year"].min(), e[e["free_allocation"].notna()]["year"].max(),
      "| surrendered rows", e["surrendered_units_total"].notna().sum())
st = ve[ve["entity_kind"] == "stationary_installation"]
print("stationary sum per year (Mt):", (st.assign(v=pd.to_numeric(st["verified_emissions_tco2e"])).groupby("year")["v"].sum() / 1e6).round(1).to_dict())
print("stationary installations with emissions per year:", st.groupby("year")["installation_id"].nunique().to_dict())

# cross-check with DEHSt VET 2025 and 2024 emissions
x = d[d["anlagen_id_unionsregister"].notna()][["anlagen_id_unionsregister", "vet_2025_tco2e", "emissionen_2024_tco2e", "zuteilung_2025_eua"]]
for yr, col, mine in [("2025", "vet_2025_tco2e", "verified_emissions_tco2e"), ("2024", "emissionen_2024_tco2e", "verified_emissions_tco2e"),
                      ("2025", "zuteilung_2025_eua", "allocation_total")]:
    a = e[e["year"] == yr][["installation_id", mine]].merge(x, left_on="installation_id", right_on="anlagen_id_unionsregister")
    a = a[a[mine].notna() & (a[mine] != "") & a[col].notna()]
    same = (pd.to_numeric(a[mine]) == pd.to_numeric(a[col])).sum()
    print(f"cross-check DEHSt {col} vs registry {mine} {yr}: compared {len(a)}, identical {same}")

print(inst[inst["in_dehst_list_2025"] == "yes"].sample(5, random_state=7)[["INSTALLATION_IDENTIFIER", "INSTALLATION_NAME", "ACCOUNT_HOLDER_NAME",
      "ADDRESS1", "POSTAL_CODE", "CITY", "ACTIVITY_TYPE", "PERMIT_IDENTIFIER", "EPER_IDENTIFICATION", "dehst_anlagen_nummer"]].to_string(index=False))
print(e[(e["installation_id"] == "1") & (e["year"].isin(["2005", "2013", "2023", "2024", "2025"]))].iloc[:, :11].to_string(index=False))
