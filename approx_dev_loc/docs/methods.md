# Approximate device location — methods

This note is the low-level companion to [overview.md](overview.md). It uses the same six sections. Sections 3 and 4 carry the match logic and the estimators. Sections 1, 2, 5, and 6 are short and point back to the overview for the full field list and how to open files.

Implementation references: [join.py](../join.py), [estimate.py](../estimate.py), [geo.py](../geo.py), [keys.py](../keys.py), [gnss.py](../gnss.py), [output.py](../output.py), [metrics.py](../metrics.py).

## 1. Data fed in

Same two primary sources as the overview: LTE Discovery CSV exports and OpenCelliD MCC gzip files (cached under the module cache unless `--cache` is set). The `--traces` directory may also contain GnssLogger files (any file whose first non-comment line is not an LTE Discovery header). The pipeline loads only the LTE columns and JSON keys described in the overview, plus `Fix,GPS` rows from logger files for scoring truth.

Values that enter the math directly:

- Serving identity: radio type (LTE/NR), MCC, MNC, TAC, full GCI, PCI.
- Serving signal: RSRP in dBm on the flat row (method B weighting only).
- Neighbors: PLMN or MCC/MNC, GCI, TAC, technology, RSRP per neighbor (method B only).
- Timing advance: integer from `richMeasurementJson` (method C only).
- Database: `lat`, `lon`, `range`, `samples`, `unit` (PCI) for matched rows.
- Truth for scoring only: observation `latitude`, `longitude`, plus `location_provider` and `accuracyMeters` for `gps_quality` (from the phone row or from an overlaid GnssLogger fix).

Reference position never updates `est_lat` / `est_lon`.

## 2. What each data point is

See [overview.md §2](overview.md#2-what-each-data-point-is) for the complete inventory, including unused columns.

For computation, the observation is keyed internally as `(source_file, modem_timestamp_ms, gci_hex)` after deduplication. The OpenCelliD index is keyed as `(radio, mcc, net, area, cell)` where `net` is MNC and `area` is TAC.

## 3. What computation occurs

### Trace file split

Files under `--traces` are classified by header: if the first non-comment line lists every required LTE Discovery column, the file is loaded as CSV. Otherwise it is parsed as a GnssLogger text log.

### GnssLogger truth overlay

After deduplication, if any GnssLogger files were present, `Fix,GPS` fixes are sorted by `UnixTimeMillis`. For each observation, `capturedTime` is interpreted as America/New_York and compared to fix times in UTC. When sample time lies strictly between two fixes whose timestamps differ by at most 2000 ms, latitude and longitude are linearly interpolated; `accuracy_meters` is the worse of the two endpoint accuracies; `location_provider` is set to `gnss`. No extrapolation. If the directory contains non-LTE files but none yield a usable `Fix,GPS` row, the run fails before download.

`gps_quality` treats `location_provider` of `gnss` like `gps` for the strict band (accuracy ≤ 10 m).

### Deduplication

Multiple CSV rows that share the same dedup key are collapsed to one observation.

1. If any duplicate has `location_quality.provider == "gps"`, keep the row with the smallest `line_no` among GPS rows.
2. Otherwise keep the row with the smallest `sample_freshness_ms` (missing freshness is treated as very large), then smallest `line_no`.

Resume during estimation skips observations whose key is not strictly after `last_obs_key` in checkpoint order: source file name, then modem timestamp, then GCI hex string.

### Index build

For each MCC present in the traces, the corresponding `{mcc}.csv.gz` is parsed. Rows that fail numeric parsing are skipped. Each valid row appends a `CellEntry` to `index[(radio, mcc, net, area, cell)]`.

When several database rows share the same key, the row with the largest `samples` is chosen later at match time via `_pick_best`.

### Serving-cell match (`match_observation`)

Attempts run in order; the first attempt that yields a usable candidate wins. Within one attempt, if multiple `CellEntry` values share the key, `_pick_best` picks maximum `samples`.

| Order | Variant | Condition |
| ----- | ------- | --------- |
| 1 | `exact` | `(radio, mcc, mnc, tac, gci)` present in index |
| 2 | `no_area` | Exactly one index key matches `(radio, mcc, mnc, cell)` ignoring area |
| 3 | `alt_radio` | Same tuple under the other radio (LTE ↔ NR) |
| 4 | `gnb_{bits}` | NR only: for `bits` in 22…32, lookup `(NR, mcc, mnc, tac, gnb_id)` where `gnb_id = nci >> (36 - bits)` |
| 5 | `lte_low8` | LTE only: lookup `(LTE, mcc, mnc, tac, eci & 0xFF)` |

For variants 4 and 5, the attempt is accepted only if the best candidate has `unit is None` or `unit == obs.pci`.

**Lookup status**

- `hit`: at least one attempt succeeded and, for `exact`, at most one candidate row (or multiple with variant not forcing ambiguous—code treats multiple exact candidates as `ambiguous`).
- `ambiguous`: multiple candidates on `exact` match; highest `samples` entry is still returned.
- `miss`: no attempt succeeded.

**PCI mismatch:** `pci_mismatch = (entry.unit is not None and entry.unit != obs.pci)` on the chosen entry.

### Neighbor match (`match_neighbor`)

Exact key only: `(technology_to_radio(neighbor), mcc, mnc, tac, gci)`. Same `_pick_best` rule. No fallback variants. Neighbor PCI is not compared to `unit`.

### Per-observation flow

For each deduped observation: `all_estimates(index, obs)` → three `EstimateRow` values → `score_row` for each → three CSV rows appended to `estimates.csv.partial`, then renamed to `estimates.csv`.

## 4. What the methods are

Each observation produces three rows in `estimates.csv`, with `method` equal to `A`, `B`, or `C`.

### Method A — serving-cell proxy

Let `m = match_observation(index, obs)`.

If `m.entry` is `None`:

- No `est_lat` / `est_lon`.
- `lookup_status` is `m.status` (typically `miss`).

Otherwise let `e = m.entry`:

```
est_lat = e.lat
est_lon = e.lon
uncertainty_m = e.range_m   # may be null if database range empty
db_samples = e.samples
```

The device is modeled at the published cell coordinates. Method A does not offset the point using signal or timing advance.

### Method B — RSRP-weighted multi-cell centroid

Build a list of weighted points `(lat, lon, w)`:

- Serving cell: if `m.entry` exists, append `(e.lat, e.lon, w_s)` with  
  `w_s = 10^(rsrp_dbm / 10)` if `obs.rsrp_dbm` is set, else `w_s = 1`.
- Each neighbor: if `match_neighbor` returns an entry, append `(ent.lat, ent.lon, w_n)` with the same weight rule on `n.rsrp_dbm`.

If the list is empty, no position (note `no_cells`).

Otherwise weighted means (see `weighted_lat_lon`):

```
w_sum = Σ w_i
est_lat = Σ (lat_i * w_i) / w_sum
est_lon = Σ (lon_i * w_i) / w_sum
```

Also computed: `max_pairwise_km`, the maximum haversine distance between any two used cell points, in kilometers.

`uncertainty_m` remains the **serving** cell’s `range_m` when the serving match had an entry, even though `est_lat` / `est_lon` may move toward neighbors.

If only the serving cell contributed, `match_note` is `single_cell` and coordinates match method A.

### Method C — LTE timing-advance distance band

Preconditions (all required):

- `obs.technology == "lte"`
- `obs.timing_advance` is an integer (from JSON)
- Serving `match_observation` returns an entry

If `technology != "lte"`: `lookup_status = unavailable`, `match_note = nr_or_other`, no position.

If timing advance missing: `unavailable`, `no_timing_advance`, no position.

If serving miss: `miss`, `no_tower_for_ta`, no position.

On success:

```
est_lat = entry.lat
est_lon = entry.lon
r = ta * 78.12          # TA_STEP_M
r_min_m = max(0, r - 39)   # TA_HALF_WIDTH_M
r_max_m = r + 39
```

The stored estimate is still the cell point. The ring `[r_min_m, r_max_m]` is a radial distance from that cell, not a new latitude/longitude solve. `uncertainty_m` is not set for C.

Constants: `EARTH_RADIUS_M = 6_371_000` for scoring; TA constants in [geo.py](../geo.py).

### Scoring (`score_row`)

When `est_lat` and `est_lon` are set:

```
error_m = haversine_m(est_lat, est_lon, obs.latitude, obs.longitude)
```

Haversine on a sphere of radius 6,371,000 m (standard great-circle distance).

`inside_range`:

- Methods A and B: if `uncertainty_m` is set, `inside_range = (error_m <= uncertainty_m)`; else null.
- Method C: if `r_max_m` is set, `inside_range = (r_min_m <= error_m <= r_max_m)` when `r_min_m` is set, else `error_m <= r_max_m`.

`gps_quality`:

- `strict` if `location_provider == "gps"` and `accuracy_meters <= 10`
- else `other`

### Design limits

- A and C never compute a new lat/lon off the cell; they use the database cell coordinates.
- B moves the point only when at least one neighbor exact-matches the database (serving alone ⇒ same as A).
- For C, `error_m` is still distance from the estimated **point** (the cell) to phone GPS. The ring is evaluated only via `inside_range`, not by changing `est_lat` / `est_lon`.

## 5. What is output

### `estimates.csv` columns (per row)

Trace identity: `source_file`, `line_no`, `captured_time`, `technology`, `plmn`, `gci_hex`, `tac`, `pci`, `modem_timestamp_ms`.

Match / method: `method`, `lookup_status`, `match_variant`, `match_note`, `pci_mismatch`, `candidate_count`.

Estimate: `est_lat`, `est_lon`, `uncertainty_m` (A/B), `r_min_m`, `r_max_m` (C), `db_samples`.

Truth and score: `truth_lat`, `truth_lon`, `gps_quality`, `error_m`, `inside_range`.

### `metrics.json`

**Global**

- `rows`: total CSV rows (three per observation).
- `method_a_hit_rate`: fraction of method-A rows with `lookup_status` in `hit`, `ambiguous`.
- `unique_observations_method_a`: distinct `(source_file, modem_timestamp_ms, gci_hex)` among A rows.
- Error stats over all rows with non-empty `error_m`: median, p67, p90, p95, `frac_within_500m_all`.

**Groups** (keyed by method, technology, source file, samples bucket, range bucket, gps_quality)

- `hit_rate_method_a` (method A groups only)
- `median_error_m`, `p67_error_m`, `p90_error_m`, `p95_error_m`
- `frac_within_100m`, `frac_within_250m`, `frac_within_500m`
- `frac_inside_range` where `inside_range` is true/false

**Buckets**

- `db_samples` → `samples_bucket`: `1`, `2-10`, `11-100`, `101+`, `unknown`
- `uncertainty_m` → `range_bucket`: `<500`, `500-2000`, `>2000`, `unknown`

### Other files

- `observations.jsonl`: serialized `Observation` objects after dedup.
- `ATTRIBUTION.txt`: OpenCelliD CC BY-SA notice, UTC retrieval time, MCC list, sha256 per file.
- `checkpoint.json`: stage, fingerprints, `last_obs_key`, `mcc_sha256`, etc.

## 6. How to view it

Use the overview for a plain-language walkthrough of reading `estimates.csv` and `metrics.json`.

To verify formulas against this note:

1. Filter `estimates.csv` by `method` and `lookup_status`.
2. For A/B rows with a hit, check `est_lat`/`est_lon` against the database row implied by `match_variant` (manual lookup) or against A = cell lat/lon.
3. For B, inspect `match_note` for `cells=…;misses=…;max_km=…` when multiple cells contributed.
4. For C on LTE hits, confirm `r_min_m` / `r_max_m` against `timing_advance` and the TA constants above.
5. Recompute `error_m` with haversine from `(est_lat, est_lon)` to `(truth_lat, truth_lon)` when you need to audit scoring.
6. In `metrics.json`, restrict to `gps_quality == "strict"` in `groups` when evaluating against the tightest phone fixes.

Run the module with `--help` for `--traces`, `--output`, `--cache`, `--restart`, and `OPENCELLID_TOKEN`.