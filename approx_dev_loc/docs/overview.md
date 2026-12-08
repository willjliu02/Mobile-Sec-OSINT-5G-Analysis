# Approximate device location — overview

The phone records which cell it is using, plus its own map position. A public cell database supplies a location for that cell. The program estimates where the phone was from the cell, then checks that estimate against the phone’s map position. The phone’s map position is the check. It is not used to place the estimate. The database locations are crowd reports, not surveyed tower sites.

This is the unfuzzed observer baseline for whether cell records and a public cell database are enough to approximate where a device was. The module does not add noise to inputs.

For how lookup and the three methods are calculated, see [methods.md](methods.md).

## 1. Data fed in

Two sources.

Phone exports from LTE Discovery: one spreadsheet per recording session. You pass a folder with `--traces`. Any other file in that folder (for example a Google GnssLogger `.txt` log) is not LTE Discovery. If the first non-comment line is not an LTE Discovery CSV header, the file is parsed as a GnssLogger.

A cell-database file from OpenCelliD for each country that appears in the LTE exports. The country file is downloaded once, then reused from cache. A free token is needed only the first time that country file is missing.

Most of the estimate comes from a handful of columns in each phone row. One column, `richMeasurementJson`, holds extra detail inside it.

## 2. What each data point is

### Phone columns that are used

- `plmn`: which mobile company the phone is on. The country part picks the database file. The company part must match the database row.
- `gci`: the cell’s own id. Used to find that cell in the database, and to tell repeated samples of the same cell apart.
- `tac`: the wider area the cell belongs to. Must match the database row.
- `technology`: whether the phone is on 4G or 5G. Must match the database row. Method C runs only for 4G.
- `pci`: a short local id for the cell tower’s signal. Used when the full cell id does not match cleanly, and to note when the database disagrees.
- `rsrpDbm`: how strong the serving cell’s signal is. Method B uses a stronger signal as a heavier pull. The other methods ignore it.
- `latitude`, `longitude`: where the phone’s map says it is, unless a GnssLogger overlay applies (below). Used only to measure how far the estimate is from the reference position.
- `accuracyMeters`: how sure that map fix is, in meters. Used only to mark the better fixes. It does not move the estimate.
- `capturedTime`: when the row was recorded. Used to label and order rows.
- `richMeasurementJson`: extra detail packed into one column. Only the items below are read.

From that extra detail:

- Who produced the map fix (`location_quality.provider`). If the same sample appears more than once, a GPS fix is kept. The same value marks a fix as high quality when it is GPS.
- How old the cell reading is (`capture_context.sample_freshness_ms`). Used only to break a tie when no GPS fix is available. The newer reading wins.
- The modem’s clock for that sample (`serving_observation.modem_timestamp_ms`, or the first serving cell’s modem timestamp). Used so the same sample is not counted twice, and so a stopped run can continue.
- Nearby cells the phone can hear (`neighbor_cells`). Method B only. For each one, the program reads the company, the cell id, the area, whether it is 4G or 5G, and the signal strength. The nearby cell’s short local id is read and then not used.
- Timing advance, under any of the names `timing_advance`, `timingAdvance`, or `ta`. How far the phone is from the serving cell, in radio steps. Method C only.

### GnssLogger overlay (scoring truth only)

From each non-LTE file in `--traces`, only `Fix,GPS` rows are kept (`LatitudeDegrees`, `LongitudeDegrees`, `AccuracyMeters`, `UnixTimeMillis`). After LTE rows are deduplicated, each observation whose `capturedTime` (read as America/New_York local time) falls strictly between two GPS fixes no more than 2 seconds apart gets an interpolated logger position. That position replaces `latitude`, `longitude`, and `accuracy_meters` on the observation; `location_provider` becomes `gnss`. Unmatched rows keep the phone’s own coordinates. Logger positions never change method A/B/C estimates (`est_lat` / `est_lon`).

**Unused phone columns:** `id`, `sourceId`, `uploadedTime`, `provider`, `simProvider`, `channel`, `band`, `bandwidthKHz`, `altitudeMeters`, `gps`, `rsrqDb`, `roaming`, `svLte`, the device and app columns, and the signal-quality columns. They name the phone, the frequency, the height, or the signal quality. None of that picks a database row or places the estimate. The yes/no `gps` column is not the map source the program uses. Device info, network status, and the signal values copied inside the extra detail are also ignored. The serving cell’s id and signal strength come from the plain columns.

### Database columns that are used

OpenCelliD rows include:

- `radio`, `net`, `area`, `cell`: the 4G-or-5G type, the company, the area, and the cell id. Together they find the row. The country comes from the file name.
- `unit`: the database’s copy of the short local cell id. Used for the loose matches and for a disagreement note.
- `lat`, `lon`: the database’s location for that cell. This is the point the methods copy or average.
- `range`: how far from that point the database still treats as the cell’s area, in meters. Methods A and B use it as the allowed error. It is not a confidence score.
- `samples`: how many reports support that row. If several rows describe the same cell, the one with the most reports is kept. The count does not move the point.

**Ignored database columns:** the country code inside the row, `changeable`, `created`, `updated`, and `averageSignal`. The program does not use when the row was added, whether it may still move, or the database’s average signal. Signal weight comes from the phone.

## 3. What computation occurs

The pipeline runs in five short steps.

1. Split files in `--traces` into LTE Discovery CSVs and GnssLogger logs.
2. Check that the LTE files have the required columns and valid values.
3. Keep one row when the same sample was saved more than once.
4. Optionally overlay GnssLogger GPS truth on matched observations (step above).
5. Look up the serving cell in the database.
6. Run the three methods on each kept reading.
7. Compare each result to the reference position (phone or overlaid logger).

If the cell is not in the database, that method has no location. See [methods.md](methods.md) for how the lookup and the three methods are calculated.

## 4. What the methods are

**A.** The phone is placed at the database location of the cell it is using. The allowed error is that cell’s published radius.

**B.** The phone is placed at an average of the serving cell and any nearby cells that are also in the database. A stronger signal pulls the average toward that cell. If no nearby cell matches, this is the same place as A. The allowed error is still the serving cell’s radius.

**C.** 4G only, and only when the phone reports how many radio steps it is from the cell, and the cell is in the database. The saved point is still the cell. The extra result is a ring around that cell. 5G, or a missing step count, or a missing cell, leaves this method with no location.

## 5. What is output

Written to the directory you pass with `--output`:

- **`observations.jsonl`**: a line-by-line copy of the kept phone readings, including neighbors and timing advance when present.
- **`estimates.csv`**: a table with three rows per reading—one per method. Each row carries which cell it was, what that method concluded, where the phone’s map said it was, and how far off the estimate was. Blank location fields mean that method did not produce a place.
- **`metrics.json`**: a summary of how often a cell was found and how large the errors are, grouped by method and other slices.
- **`ATTRIBUTION.txt`**: credit for the database, with the download time and a fingerprint of each country file used.
- **`checkpoint.json`**: progress so a stopped run can continue. Use `--restart` to discard prior output in that directory and run from scratch.

## 6. How to view it

Run `python3 -m approx_dev_loc --help` for flags and defaults.

Open **`estimates.csv`**. Each reading has three rows, one per method (`method` column). A location exists when the estimated latitude and longitude columns are filled in. The error column is the distance from that point to the phone’s map position. The inside-range column says whether that distance falls inside the method’s stated band. Rows marked strict in the GPS quality column are the ones whose map fix came from GPS and was accurate to 10 meters or better.

Open **`metrics.json`** for rollups: how often method A found a cell, and what share of errors fall inside 100, 250, and 500 meters, among other percentiles.

**How to read each method’s claim.** Method A says the phone is at the cell. Method B says the phone is between the cells it can hear, closer to the stronger ones. Method C says the phone is somewhere on a ring around the cell, while the saved point is still the cell—so its error is still the distance to the cell, and the inside-range check is the ring.

A missing location means the cell was not found. It is not a measured map error.

For formulas, match variants, and column-to-field mapping, see [methods.md](methods.md).