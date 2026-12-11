# Approximate device location — overview

The phone records which cell it is using, plus its own map position. A public cell database supplies a location for that cell. The program estimates where the phone was from the cell, then checks that estimate against the phone’s map position. The phone’s map position is the check. It is not used to place the estimate. The database locations are crowd reports, not surveyed tower sites.

This is the unfuzzed observer baseline for whether cell records and a public cell database are enough to approximate where a device was. The module does not add noise to inputs.

Methods **A**, **B**, and **C** are the original OpenCelliD baseline (one observation at a time). Method **R** builds a **radio table** from **every** LTE Discovery CSV in `--traces`, links channel and PCI to cell identities learned from serving rows, fills gaps in passes, and averages serving plus **heard** neighbors. Formulas and pass rules: [methods.md](methods.md) (radio table and method R).

## 1. Data fed in

Three inputs in practice.

1. **Phone exports** from LTE Discovery: one spreadsheet per recording session. You pass a folder with `--traces`. Any other file in that folder (for example a Google GnssLogger `.txt` log) is not LTE Discovery. If the first non-comment line is not an LTE Discovery CSV header, the file is parsed as a GnssLogger.

2. **OpenCelliD** MCC gzip per country in the traces. Downloaded once, then cached. A free token is needed only the first time that country file is missing.

3. **Cross-session serving votes** (implicit): deduped LTE serving rows from **all** CSVs in `--traces` teach `(operator, EARFCN, PCI) → cell id` for method R. There is no separate vote file.

Most estimates still come from a handful of flat columns plus `richMeasurementJson`.

## 2. What each data point is

### Phone columns that are used

- `plmn`: which mobile company the phone is on. The country part picks the database file. The company part must match the database row.
- `gci`: the cell’s own id. Used to find that cell in the database, and to tell repeated samples of the same cell apart.
- `tac`: the wider area the cell belongs to. Must match the database row.
- `technology`: whether the phone is on 4G or 5G. Must match the database row. Method C and method R run only for 4G.
- `pci`: a short local id for the cell tower’s signal. Used for loose serving matches in A and for the radio key in R. Not sufficient alone to name a neighbor cell.
- `rsrpDbm`: how strong the serving cell’s signal is. Methods B and R use stronger signal as a heavier pull in a centroid. A and C ignore it.
- `latitude`, `longitude`: where the phone’s map says it is, unless a GnssLogger overlay applies (below). Used only to score error. They never move `est_lat` / `est_lon`.
- `accuracyMeters`: how sure that map fix is, in meters. Used only to mark the better fixes.
- `capturedTime`: when the row was recorded. Used to label and order rows.
- `richMeasurementJson`: extra detail packed into one column. Only the items below are read.

From that extra detail:

- Who produced the map fix (`location_quality.provider`). Dedup prefers GPS; marks strict quality when GPS and accuracy ≤ 10 m.
- How old the cell reading is (`capture_context.sample_freshness_ms`). Dedup tie-break only.
- The modem’s clock (`serving_observation.modem_timestamp_ms`, or the first serving cell’s modem timestamp). Dedup and resume keys.
- **Serving EARFCN** (`serving_cells[].arfcn` when `cell_id` matches flat `gci`): downlink channel for the serving cell. Used for method R’s serving radio key. The flat CSV **`channel`** column is not used (it often disagrees with JSON or is a sentinel).
- **Nearby cells** (`neighbor_cells`), stored two ways on each observation:

| Stored field | Source in JSON | Used by |
|--------------|----------------|---------|
| `neighbors` | Entry has `cell_id` or `gci` | Method **B** only (OpenCelliD exact match on neighbor GCI) |
| `heard` | Valid LTE `arfcn` (EARFCN) and PCI 0–503 | Radio table + method **R** (even when cell id is missing) |

For each `heard` entry the program reads EARFCN, PCI, optional PLMN (or MCC/MNC), technology, and `rsrp_dbm` / `dbm`. It does **not** use neighbor timing advance, band name, or PCI without EARFCN to identify the cell in R.

**Neighbor identity for R** is always the triple **`(plmn or serving plmn, earfcn, pci)`**. PCI on a different channel is a different key. Cell id appears only after serving bind, or stays empty for `coheard` rows.

**Validity:** PCI `-1` and missing/sentinel EARFCN (e.g. `-2147483648`) do not form radio keys. Neighbors without PLMN in JSON are treated as the **serving operator** when building keys.

- Timing advance (`timing_advance`, `timingAdvance`, `ta`) on the serving observation: method C only.

**`observations.jsonl`** includes `earfcn` and `heard` after parsing. Regenerate with **`--restart`** if an older run’s jsonl predates these fields.

### GnssLogger overlay (scoring truth only)

From each non-LTE file in `--traces`, only `Fix,GPS` rows are kept. After LTE dedup, strict time bracketing can replace `latitude`, `longitude`, and `accuracy_meters` with interpolated logger values; `location_provider` becomes `gnss`. Logger positions never change method A/B/C/R estimates.

**Unused for estimates:** flat `channel`, most device and RF metadata, and OpenCelliD `unit` (PCI) for mapping neighbor PCI in R—in many US dumps `unit` is only `0` or `-1`.

### Database columns that are used

OpenCelliD rows: `radio`, `net`, `area`, `cell`, `lat`, `lon`, `range`, `samples`; `unit` for A’s loose matches only—not for neighbor PCI in R. EARFCN is not in the database export.

### Limits (neighbor linkage)

- Cannot tell a neighbor belongs to **another operator** if the JSON omits PLMN (exports often do).
- If two **towers** tie in votes for the same `(plmn, earfcn, pci)`, the key is omitted; R cannot use that PCI.
- **Co-heard** fails if the PCI is ever heard beside two different sites, or beside no bound sibling on any snapshot.

## 3. What computation occurs

### Problem method R solves

LTE Discovery `neighbor_cells` usually list **EARFCN and PCI** but **no global cell id**. OpenCelliD is keyed by cell id, not by channel or PCI. Elsewhere in the same `--traces` folder, serving rows report the same **operator + EARFCN + PCI** with a full cell id. Method R learns that mapping from collected data, looks up coordinates, then fills remaining gaps in **iterative passes**.

### Pipeline steps

| Step | What runs | Neighbor-relevant outcome |
|------|-----------|---------------------------|
| 1 | Parse / validate CSV | Each `neighbor_cells[]` row → candidate `heard` entry |
| 2 | Dedupe observations | Serving-bind votes use one row per sample |
| 3 | GNSS overlay (optional) | Scoring only; table unchanged |
| 4 | Load OpenCelliD index | Lookup after a **cell id** is known for a radio key |
| 5a | **Serving bind** (once) | Serving `(plmn, earfcn, pci)` → `eci` + `tac` when votes pass |
| 5b | **Pass loop** | Coordinates for keys (including those only seen as neighbors) |
| 6 | Write `radio_index.csv`, `estimates_R.csv` | One row per bound key; method R per observation |
| 7 | A/B/C → `estimates_A/B/C.csv`, `metrics.json` | B still ignores neighbors without cell id; `metrics.gap` from step 6 |

See [methods.md §3](methods.md#3-what-computation-occurs) for predicates and [neighbor linkage table](methods.md#neighbor-linkage-decision-table).

### Process steps and neighbor linkage (checklist)

1. **Parse** — EARFCN valid and PCI 0–503 → `heard`; label `(plmn?, earfcn, pci)`.
2. **Serving bind** — Only **serving** rows vote; one **site** (tower) must win a strict majority; pick sector and TAC. Neighbors do not vote, but share the key when they use the same triple.
3. **OpenCelliD** — Exact `(tac, cell id)` → lat/lon/range for bound keys.
4. **Co-site** — Sibling sector on same tower inherits from an OpenCelliD-hit sector (donor not chainable).
5. **Co-heard** — Heard-only PCI: on every snapshot, other keys on that row must imply **one** tower site; same site across all snapshots → copy that tower’s OpenCelliD coordinates; identity stays channel+PCI only.
6. **Method R** — Look up each `heard` neighbor by triple; if located, weight into centroid by RSRP like B.

**How to read linkage in outputs:** `radio_index.csv` `source` and `filled_pass` show which step linked a PCI (`serving`, `opencellid`, `cosite`, `coheard`). `estimates_R.csv` `match_note` includes `sources=` for the centroid. Missing `lat` → counted in `misses=`.

### Iterative radio table (plain language)

```mermaid
flowchart TD
  allTraces[All deduped LTE observations] --> serveBind[Serving votes per radio key]
  serveBind --> passLoop[Pass loop]
  passLoop --> ocid[OpenCelliD exact lookup]
  ocid --> cosite[Co-site sibling fill]
  cosite --> coheard[Co-heard PCI fill]
  coheard --> check{Pass added anything?}
  check -->|yes| passLoop
  check -->|no| radioOut[radio_index.csv]
  radioOut --> methodR[Method R per observation]
  methodR --> gapOut[estimates_R.csv and metrics.gap]
```

1. **Serving bind (once)** — Count cell ids per `(plmn, earfcn, pci)`. Group sectors by tower (`eci >> 8`). Bind only if one tower wins strictly more votes than all others combined; pick the most common sector on that tower. Example: PCI 276 on EARFCN 925 usually maps to one sector; a few stray rows on another sector of the **same** tower count toward that tower, not as a second tower.

2. **Repeat passes** until a pass adds nothing, each pass in order:
   - **OpenCelliD** — Exact database key only (no method A fallbacks).
   - **Co-site** — Missing sector on a located tower copies the best sibling’s coordinates.
   - **Co-heard** — PCI never serving but always heard with keys already tied to one tower on that channel.

3. **Stop** when one full pass adds zero new bindings or coordinates.

4. **Why multiple passes** — A heard-only PCI (e.g. 278) may resolve only after siblings (276, 277) gain coordinates in an earlier pass. Consecutive PCIs on one channel often mean three sectors; the code does **not** require consecutive numbers—only co-heard and single-site checks.

**Non-goals for R:** GPS never places the estimate; NR gets no R location; method B unchanged.

### Worked example (conceptual)

The phone is **serving** on one band with a full cell id in OpenCelliD. On the same snapshots it **hears** neighbors on EARFCN 925 with PCI 276, 277, and 278 but no cell ids. Other walks in the folder **serve** on 925/276 or 925/277, so the table binds those keys to sector cell ids. OpenCelliD has one sector; **co-site** places the sibling sector. **Co-heard** places 278 when every snapshot that lists 278 also lists located 276/277 on the same tower. Method R then averages serving plus those located neighbors, weighted by signal strength.

### Classic A/B/C (step 7)

After the radio table, each observation still gets serving lookup with fallbacks and methods A, B, C as before. If the cell is not in the database, that method has no location. See [methods.md](methods.md).

## 4. What the methods are

**A.** Phone at the database location of the serving cell. Allowed error = that cell’s published radius.

**B.** RSRP-weighted average of serving plus **`neighbors`** with cell id and OpenCelliD hit. Without neighbor hits, same as A. Allowed error = serving radius only.

**C.** 4G only with timing advance and database serving hit. Point at cell; ring for `inside_range`. No new centroid.

**R.** RSRP-weighted average of serving plus **`heard`** neighbors whose `(plmn, earfcn, pci)` resolved in the radio table. Built from **all** traces in the folder. Allowed error = largest `range` among cells in the average. No timing ring.

**A+**, **B+**, **C+**, and **R+** smooth each method’s own snapshot over time (decayed history, speed/accel gate, coast on short misses). They are written after the stateless files; see [stateful.md](stateful.md).

| | B | R |
|---|---|---|
| Neighbor identity | Cell id in JSON + OpenCelliD | EARFCN + PCI; table supplies location |
| Serving location | `match_observation` fallbacks | Table entry for serving triple |
| Data scope | Single observation | Whole `--traces` folder for table |
| Average | RSRP-weighted centroid | Same weight rule |
| Uncertainty | Serving `range` only | Max `range` among contributors |
| Timing ring | N/A | Never on R |

## 5. What is output

Written to `--output`:

- **`observations.jsonl`**: deduped readings, including `neighbors`, `heard`, `earfcn`, timing advance when present.
- **`estimates_A.csv`**, **`estimates_B.csv`**, **`estimates_C.csv`**: **one row per reading** for methods A, B, and C (same columns as before).
- **`estimates_R.csv`**: **one row per reading**, `method` = `R`.
- **`estimates_A+.csv`** … **`estimates_R+.csv`**: same one-row-per-reading shape plus `speed_m_s`, `accel_m_s2`, `state_mode` (see [stateful.md](stateful.md)).
- **`radio_index.csv`**: one row per bound `(plmn, earfcn, pci)` with `eci`, `tac`, `lat`, `lon`, `range_m`, `samples`, `source` (`serving` | `opencellid` | `cosite` | `coheard`), `votes`, `filled_pass`. `eci`/`tac` often empty for `coheard`.
- **`metrics.json`**: `global` and `groups` from **A/B/C only**; top-level **`gap`** from `estimates_R.csv`; **`stateful`** rollups per plus file when present.
- **`ATTRIBUTION.txt`**, **`checkpoint.json`**: as before. **`--restart`** also removes `radio_index.csv` and all stateless and plus estimate CSVs.

## 6. How to view it

Run `python3 -m approx_dev_loc --help` for flags.

**`estimates_{A,B,C}.csv`** — one method per file; strict `gps_quality` for tightest phone fixes. Method A at the cell; B toward heard cells with ids; C ring around cell.

**`radio_index.csv`** — Start here to see how EARFCN/PCI tied to a cell or site (`source`, `filled_pass`).

**`estimates_R.csv`** — `lookup_status` hit / miss / unavailable (non-LTE); `match_note`: `cells`, `misses`, `max_km`, `pass`, `sources`. Compare `error_m` and `inside_range` to the same observation’s A/B/C rows. `tri_viz` loads this file when present; use `python3 -m tri_viz --method R` for R only.

**`metrics.json`** — Compare `global` (A/B/C) vs `gap` (R). If checkpoint `stage=done`, the run exits without recomputing unless you use **`--restart`**.

For formulas, linkage predicates, and audit steps, see [methods.md](methods.md).

To compare two `--output` folders—or methods across them with `RUN:A RUN:R` syntax—run `python3 -m approx_dev_loc.compare` and read [compare_metrics.md](compare_metrics.md) for operands and each table row.