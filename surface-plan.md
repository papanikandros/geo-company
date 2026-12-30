# Surface plan — one surface per company, no surface used twice

State 2026-12-30. Nothing here is built. Research behind it:
`reports/Company surface allocation Germany.md` (notes in `research_notes/`).

## Goal (user, 2026-12-30)

Every company / organisation gets the surface it works on, as accurately as possible:
site area (Betriebsgelände) plus floor area of all storeys (Bürofläche, halls, shops).
No square metre belongs to two entities. Later use: relate energy use (kWh per year) to
surface, per industry class. ALKIS (the official land register map of the German states:
parcels and buildings) joins later and must fit without a redesign.

## Where we stand (measured on Bremen, 30 058 rows)

- Today's `grounds_area_m2` is the own polygon, else the smallest land-use zone around
  the point. Every row in a zone gets the WHOLE zone.
- Sum of the zone surfaces over all rows: 3 030 km². Real area of those zones: 52 km²
  (Bremen has 419 km²). The zone value is counted about 58 times.
- 13 014 rows use a zone; only 214 are alone in theirs, 6 408 share it with more than 50.
- 20 593 rows lie inside a building; only 7 875 (38 %) are alone in it. Giving each row
  its building would count 67 km² where 10 km² exist.
- Storey tag on 30 % of Bremen's buildings (10 % in Germany), height tag on 1 %.

## What research found (short)

- No published method does this task (known companies at points → non-overlapping floor
  and site areas, validated). It has to be assembled.
- Closest rule (freight model SimMobility): area per establishment = sector rate ×
  employees + constant, rescaled so the sum equals the building's floor area.
- Only measured approach: 3DStock (England): tax-surveyed floor area per storey and
  tenant. Germany has no open equivalent. Its useful idea: the "self-contained unit" =
  smallest group of buildings no tenant crosses; compare energy at that level when the
  split inside is uncertain.
- Floor area = footprint × storeys. Storeys from the cadastre beat height; height ÷ 2.76 m
  overestimates in 92 % of buildings. Volume × 0.32 overstates non-residential area by
  about two thirds. Halls count as one storey. Expected error 20–40 % per building.
- ALKIS is open in 15 of 16 states (Bavaria: outlines, 3D model and actual use open,
  parcels paid). 3D building models (LoD2) open in at least 12 states. ETHOS.BUILDA
  (Jülich, 21 GB, ODbL): every German building with footprint and height.
- No open dataset states a floor area per company. German energy surveys scale by
  employees, not area; scatter inside a branch is a factor of 2–3 per company.
- For manufacturing, floor area explains little (process energy); site area appears in
  no benchmark. Our validation points are therefore the real test.

## My take

1. Two values, not one. `floor_area_m2` (inside buildings, all storeys) and
   `site_area_m2` (the plot, buildings included). They answer different questions:
   offices and shops scale with floor area, yards / tank farms / landfills with site area.
2. The core is a LINK TABLE, not a column: entity × surface unit × share × method. The
   columns on the company table are sums over it. "No surface twice" then is a testable
   invariant: shares per unit sum to at most 1.
3. The split inside a shared building is the weak point. Without employee counts it is a
   rule of thumb (sector weights). I would say so in the data: a confidence class per row,
   and the unsplit unit kept, so the energy analysis can run on single-occupier rows first.
4. Our table does not list every occupant (flats, firms we do not have). A shared unit
   needs a reserve share, else the listed firms get too much.
5. The earlier four-point proposal stays for points 2–4 (site polygons, donor kind +
   donor id, address fallback). Point 1 (building footprint per row) is replaced by the
   link table — it would double count.

## Design

Surface units, each with id, geometry, area, source:
- building group: touching footprints merged (one outline = one building in only 69 %
  of non-residential cases); floor area = Σ footprint × storeys
- site polygon: works, plant, farmyard, quarry, landfill, school, hospital, own polygon
- parcel (ALKIS, later)
- zone remainder: land-use zone minus site polygons and parcels already claimed,
  × about 0.8 (internal roads)

Linking an entity to a building, method recorded per row:
inside a footprint → same street + house number → nearest footprint within a limit.

Storeys, source recorded: cadastre (ALKIS / LoD2) → OSM `building:levels` → height ÷ a
storey height per building type → default per type (hall 1). Storey heights calibrated
on the 4 million OSM buildings that carry both tags.

Split of a shared building: weight = sector floor rate (× employees when known) +
constant; reserve for dwellings and unlisted occupants; shares rescaled to the floor area.
Level tags on the points (`level`, `addr:floor`) used where present.

Site area: own polygon → site polygon → parcel(s) under the entity's buildings →
share of the zone remainder, divided by building footprint (alternative to test:
nearest-building cells). An entity with several buildings on one site gets all of them.

Columns on the company table (additive): `floor_area_m2`, `site_area_m2`,
`surface_method`, `surface_confidence` (measured | single occupier | split | zone share),
`surface_shared_n`, `surface_unit_ids`. `grounds_area_m2` stays as it is until the new
values are validated, then becomes an alias of `site_area_m2`.

## Phases (each needs its own go)

- Phase 0 — decisions below; validation set loaded and matched to table rows.
- Phase 1 — Bremen with OSM only: units, links, storeys, split, invariant tests, preview
  map of units coloured by entity. No download.
- Phase 2 — heights: ETHOS.BUILDA or the state 3D models (download, volume stated first).
- Phase 3 — ALKIS pilot where it is open and small (Bremen, Hamburg): parcels, building
  function, storeys. Gives a second estimate to compare the OSM-only one against.
- Phase 4 — validation against the energy points: log-log fit with a sector term,
  electricity and heat apart, leave-one-out; which surface measure predicts best.
- Phase 5 — Germany; one ALKIS loader per state in `scripts/fetch_sources/`, yearly refresh.

## Open questions for the user

1. Validation points: how many, which industries, electricity / gas / total, one site
   each or company totals? Where is the file?
2. Which rows get a surface: all named rows (shops, practices, restaurants too) or
   organisations / industrial rows only? All occupants must take part in the split even
   if only some are reported.
3. Energy-plant rows (a solar roof of the plant register): the operator does not work
   there. Exclude plant-only rows from the split?
4. Employee counts would be the best split weight. Is the company-size route
   (`company-size-plan.md`) expected to deliver them, and when?
5. Agree on two values (floor area and site area) instead of one?
6. Floor area as gross area of all storeys (convertible to net with × 0.85)?
7. Which state should be the ALKIS pilot besides Bremen?

## Risks

- Tenant split without employees: rough; error per company likely a factor of 2.
- Points outside any footprint (geocoded registers): a vendor study found 45 % for
  Overture places in the US; our Bremen figure is 31 %.
- OSM buildings are about 70–83 % of the official count; gaps hit rural halls.
- ALKIS differs per state in format, licence and storey fill rate (unverified).
