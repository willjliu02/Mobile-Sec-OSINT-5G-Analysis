# Approximate device location — methods

This note is the low-level companion to [overview.md](overview.md). It uses the same six sections. Sections 3 and 4 carry match logic, the radio table, and estimators A–C and R.

Implementation references: [join.py](../join.py), [estimate.py](../estimate.py), [stateful.py](../stateful.py), [resolve.py](../resolve.py), [traces.py](../traces.py), [geo.py](../geo.py), [keys.py](../keys.py), [gnss.py](../gnss.py), [output.py](../output.py), [metrics.py](../metrics.py), [pipeline.py](../pipeline.py).

## 1. Data fed in

Same primary sources as the overview: LTE Discovery CSV exports and OpenCelliD MCC gzip files (cached under the module cache unless `--cache` is set). GnssLogger files for scoring truth.

Values that enter the math directly:

- Serving identity: radio type (LTE/NR), MCC, MNC, TAC, full GCI, PCI.
- Serving signal: RSRP in dBm on the flat row (methods B and R weighting).
- **Method B neighbors:** PLMN or MCC/MNC, GCI, TAC, technology, RSRP (`Observation.neighbors` only).
- **Method R:** `Observation.earfcn`, `Observation.heard`, `NeighborObs.earfcn`, optional `NeighborObs.gci`; radio key `RadioKey(plmn, earfcn, pci)`; LTE site id `eci >> 8` (20-bit eNodeB, same split family as `lte_cell_low8` in [keys.py](../keys.py)); `CellFix` (`eci`, `tac`, `lat`, `lon`, `range_m`, `samples`, `source`, `votes`, `filled_pass`).
- Timing advance: integer from JSON (method C only).
- Database: `lat`, `lon`, `range`, `samples` for matched rows; `unit` for A loose matches only—not for R neighbor PCI.
- Truth for scoring: observation `latitude`, `longitude`, `location_provider`, `accuracy_meters` / GNSS overlay.

Reference position never updates `est_lat` / `est_lon`.

## 2. What each data point is

See [overview.md §2](overview.md#2-what-each-data-point-is) for the full field inventory.

Observation dedup key: `(source_file, modem_timestamp_ms, gci_hex)`. OpenCelliD index key: `(radio, mcc, net, area, cell)` with `net` = MNC, `area` = TAC. Serialized jsonl includes `heard` and `earfcn`.

## 3. What computation occurs

### End-to-end process

| Step | Component | Neighbor-relevant outcome |
|------|-----------|---------------------------|
| 1 | [traces.py](../traces.py) parse | `neighbor_cells[]` → `heard` when checks pass |
| 2 | Dedupe | One vote per sample for serving bind |
| 3 | [gnss.py](../gnss.py) overlay | Scoring only |
| 4 | Index build | Used after `eci`/`tac` known |
| 5a | `_bind_serving_keys` | Serving triple → `eci`, `tac` |
| 5b | `resolve` pass loop | Coordinates for keys (incl. heard-only PCI) |
| 6 | `write_radio_index`, `estimate_r`, `estimates_R.csv` | Per-obs R |
| 7 | `all_estimates` → `estimates_A/B/C.csv` | B uses `neighbors` with GCI only |

### Trace file split

LTE Discovery if header has required columns; else GnssLogger text log.

### GnssLogger truth overlay

As in prior doc: bracketed interpolate, `location_provider = gnss`, no effect on estimates.

### Deduplication

GPS preference, else min `sample_freshness_ms`, else min `line_no`. Resume skips observations not after `last_obs_key`.

### Index build

`index[(radio, mcc, net, area, cell)]` list of `CellEntry`; `_pick_best` by `samples` at match time.

### Radio table (`resolve`)

#### Parsing prerequisites ([traces.py](../traces.py))

- `_valid_earfcn`: non-negative int; reject sentinel `-2147483648`.
- `_valid_pci`: `0 <= pci <= 503`.
- `_heard_from_cell`: build `NeighborObs` for `heard` without requiring GCI.
- `_neighbor_from_cell`: requires GCI → `neighbors` only (method B).
- `_serving_earfcn`: `serving_cells[].arfcn` where `cell_id` matches flat `gci`.
- Votes use **deduped** observations only.

#### Serving bind (`_bind_serving_keys`) — once

For each LTE observation with valid serving `RadioKey(obs.plmn, obs.earfcn, obs.pci)`:

```
vote_site[rk][eci >> 8] += 1
vote_eci[rk][(eci, tac)] += 1
```

For each `rk`:

```
total = sum(vote_site[rk].values())
best_site = argmax vote_site[rk]
if best_site_votes <= total - best_site_votes: skip rk   # site majority
eci = argmax vote_eci[rk] among (eci,tac) with eci >> 8 == best_site
tac = plurality tac for chosen eci
radio[rk] = CellFix(eci, tac, source=serving, votes=total, lat/lon unset)
```

Ambiguity: tied site votes → `rk` absent. **Site majority first**, not plurality of ECIs across sites.

Neighbors **never** vote; serving rows elsewhere bind keys that neighbors only **hear**.

#### Pass loop (`resolve`)

```
pass_no = 0
loop:
  pass_no += 1
  added = _fill_opencellid + _fill_cosite + _fill_coheard
  if added == 0: break
return radio, pass_no
```

Serving bind **not** repeated inside the loop.

**Increments `added`:**

- OpenCelliD: each `CellFix` gaining first coordinates (may update every radio key sharing same `plmn, eci, tac`).
- Co-site: each sector gaining first coordinates.
- Co-heard: each key gaining first coordinates; may `radio[rk] = CellFix(eci=None, votes=0, ...)`.

#### OpenCelliD fill (`_fill_opencellid`)

- Lookup `(LTE, mcc, mnc, tac, eci)` via `_lookup`; `_pick_best` by `samples`.
- No `match_observation` fallbacks.
- `_apply_coords`: sets `source=opencellid`, `filled_pass=pass_no`.

#### Co-site fill (`_fill_cosite`)

- Group `(plmn, eci >> 8)`.
- Donor: `source == opencellid`, max `samples` (cosite rows **not** donors).
- Recipients: `eci` set, `lat` null → copy donor lat/lon/range_m/samples, `source=cosite`.

#### Co-heard fill (`_fill_coheard`)

Keys on observation: `_obs_radio_key` + each `heard` LTE `_neighbor_radio_key`.

For candidate `rk` without `lat`:

Per observation where `rk` appears, `sites = { _site_for_key(radio, j) for j in keys_on_obs, j != rk }` (requires `j` in table with non-null `eci`).

- Reject if any obs has `|sites| != 1` or empty `sites`.
- Reject if observations disagree on the single site.
- Donor: max `samples` among `source == opencellid` on that `(plmn, site_id)`.
- Copy coords; `eci`/`tac` stay null; `source=coheard`.

Site identification for co-heard uses **bound ECIs only**, not cosite donors.

#### Finiteness

Coordinates and table entries only increase; each productive pass adds ≥1 binding or coordinate; bounded by distinct radio keys and observations.

#### Pipeline placement ([pipeline.py](../pipeline.py))

After `load_mcc_index`, before A/B/C resume loop: `resolve` → `write_radio_index`, `estimate_r` for all observations → `estimates_R.csv`. Re-run on resume (deterministic; no checkpoint stage). After A/B/C: `metrics["gap"] = compute_metrics(estimates_R.csv)` merged into `metrics.json` without changing existing `global` / `groups`.

### Neighbor linkage decision table

| Step | Function | Input characteristics | Check / predicate | Output on success | On failure |
|------|----------|----------------------|---------------------|-------------------|------------|
| Parse | `_heard_from_cell` | `arfcn`, `pci`, tech | Valid EARFCN; PCI 0–503 | `heard` entry; identity `(plmn?, earfcn, pci)` | Omit from `heard` |
| Parse | `_neighbor_from_cell` | `cell_id`/`gci` | GCI present | `neighbors` for B | — |
| Serving bind | `_bind_serving_keys` | Serving `plmn, earfcn, pci, gci, tac` | Valid serving key; site strict majority; ECI/TAC plurality | `CellFix` with `eci`, `tac`, `source=serving` | Key absent |
| OpenCelliD | `_fill_opencellid` | `eci`, `tac`, `plmn` | Exact index hit | `lat`, `lon`, `range_m`, `samples`, `opencellid` | No coords |
| Co-site | `_fill_cosite` | `eci >> 8` | Donor `opencellid` on site | `cosite` coords for missing sectors | No coords |
| Co-heard | `_fill_coheard` | `heard` PCI + co-keys on obs | Per-obs exactly one other-site; global same site | `coheard` coords; `eci` null | Key unlocated |
| Method R | `estimate_r` `add` | `heard` triple + table | `radio[key].lat` set | Weighted contributor | `misses++` |
| Method R | `estimate_r` | RSRP | After identity resolved | Weight `10^(rsrp/10)` or 1 | — |

### Serving-cell match (`match_observation`) — methods A/B/C

Unchanged. Variants: `exact`, `no_area`, `alt_radio`, `gnb_{bits}`, `lte_low8` with PCI check on loose attempts.

### Neighbor match (`match_neighbor`) — method B only

Exact `(radio, mcc, mnc, tac, gci)` on `Observation.neighbors`. Does not read `heard`.

### Per-observation flow

**Gap path:** `estimate_r(radio, obs)` → `score_row` → one row in `estimates_R.csv` (`ESTIMATE_FIELDS` in [output.py](../output.py)).

**Classic path:** `all_estimates(index, obs)` → three `EstimateRow` → `score_row` each → append `estimates_{A,B,C}.csv.partial`.

## 4. What the methods are

Each observation: **one** row each in `estimates_A.csv`, `estimates_B.csv`, `estimates_C.csv`, and `estimates_R.csv`. After those are written, the pipeline emits matching **A+** / **B+** / **C+** / **R+** rows in separate CSVs using [stateful.py](../stateful.py) (see [stateful.md](stateful.md)).

### Method A — serving-cell proxy

`m = match_observation(index, obs)`. On hit: `est_lat/lon = entry.lat/lon`, `uncertainty_m = entry.range_m`.

### Method B — RSRP-weighted multi-cell centroid

Serving + `match_neighbor` on each `obs.neighbors` with GCI. Weights `10^(rsrp/10)`. `uncertainty_m` = serving range only. `match_note` `single_cell` or `cells=…;misses=…;max_km=…`.

### Method C — LTE timing-advance distance band

Serving point + ring `r_min_m` / `r_max_m` from TA constants in [geo.py](../geo.py). `uncertainty_m` unset.

### Method R — radio table centroid ([estimate.py](../estimate.py) `estimate_r`)

**Preconditions:** `technology == lte` else `lookup_status = unavailable`, `match_note = nr_or_other`.

**Contributors:**

1. Serving: `radio.get(RadioKey(plmn, earfcn, pci))` if `lat` set; weight `obs.rsrp_dbm`.
2. Each `heard` LTE neighbor: `RadioKey(n.plmn or obs.plmn, n.earfcn, n.pci)` if `lat` set; weight `n.rsrp_dbm`.
3. Dedupe by `eci` if set else `RadioKey`.
4. Unresolved slots increment miss count.

**Estimate:**

```
weighted_lat_lon on (lat, lon, weight) contributors
uncertainty_m = max(range_m) over contributors with range, else null
db_samples = min(samples) over contributors with samples
r_min_m = r_max_m = null
lookup_status = miss if no contributors else hit
match_variant = radio
match_note = cells=n;misses=m;max_km=…;pass=…;sources=…
```

`score_row`: `error_m`, `inside_range` from `uncertainty_m` only (not C ring). `pci_mismatch = false`. `candidate_count = len(contributors)`.

### Scoring (`score_row`)

Haversine to truth. A/B/R: `inside_range` when `error_m <= uncertainty_m` if set. C: ring band.

`gps_quality`: `strict` if GPS/GNSS and `accuracy_meters <= 10`.

### Design limits

- A and C use database cell coordinates only.
- B moves only when `neighbors` (with GCI) hit OpenCelliD; same JSON may populate `heard` without GCI for R.
- R never uses `match_observation` fallbacks for table coordinates.
- Table quality depends on trace coverage; heard-only PCI needs co-heard or serving bind elsewhere.
- OpenCelliD export has no EARFCN; R does not use `unit` for neighbor PCI.
- For C, ring does not move `est_lat`/`est_lon`; for R, no ring at all.

## 5. What is output

### `estimates_A.csv`, `estimates_B.csv`, `estimates_C.csv`

Same schema as before; one row per observation per file.

### `estimates_R.csv`

Same columns; `method` always `R`; one row per observation.

### `radio_index.csv`

Columns: `plmn`, `earfcn`, `pci`, `eci`, `tac`, `lat`, `lon`, `range_m`, `samples`, `source`, `votes`, `filled_pass`. Empty `eci`/`tac` allowed for `coheard`.

### `metrics.json`

```json
{
  "global": { "...": "A/B/C rows only" },
  "groups": [ "..." ],
  "gap": {
    "global": { "...": "method R rows only" },
    "groups": [ "..." ]
  }
}
```

`compute_metrics` on gap file: all rows have `method == R`; `hit_rate_method_a` in gap groups is not meaningful.

### Other files

- `observations.jsonl`: includes `heard`, `earfcn`.
- `clear_run_state` removes `radio_index.csv` and all `estimates_{A,B,C,R}.csv` (and legacy combined names).
- `ATTRIBUTION.txt`, `checkpoint.json`: unchanged.

## 6. How to view it

Overview: plain-language reading of outputs.

Audit **A/B/C:**

1. Filter each `estimates_{method}.csv` by `lookup_status`.
2. A/B hits: `est_lat`/`est_lon` vs database / variant.
3. B: `match_note` cells/misses/max_km.
4. C: `r_min_m`/`r_max_m` vs TA.
5. Recompute `error_m` haversine to truth.
6. `metrics.json` `groups` with `gps_quality == strict`.

Audit **R and radio table:**

7. Rebuild linkage from `radio_index.csv` sources: serving → opencellid → cosite → coheard.
8. Check `filled_pass` on keys filled in later passes (co-heard chaining).
9. Recompute R centroid from `radio_index` coords + weights for one `estimates_R.csv` row.
10. Confirm R `inside_range` uses `uncertainty_m`, not TA ring.
11. Same observation: B `single_cell`/`no_cells` vs R `match_note` `cells=`.
12. Evaluate `metrics.gap` with `gps_quality == strict` in gap `groups`.

Run `python3 -m approx_dev_loc --help` for `--traces`, `--output`, `--cache`, `--restart`, `OPENCELLID_TOKEN`.