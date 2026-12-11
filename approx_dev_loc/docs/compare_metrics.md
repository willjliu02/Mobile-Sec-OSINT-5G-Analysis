# Compare command — metrics reference

`python3 -m approx_dev_loc.compare` reads `estimates_{A,B,C,R}.csv` from two pipeline output directories and prints one ASCII table per **method** and **slice**. Full field definitions for the CSVs: `python3 -m approx_dev_loc --help`. Estimator behavior: [overview.md](overview.md), [methods.md](methods.md).

## Big picture

Use compare when you have two runs on the **same walk** (or the same samples keyed the same way) and want to see whether coverage or accuracy changed. Method **A** in run 1 is always compared to method **A** in run 2, not to B or R. Rows in each estimate file are one sample; the same sample across files is `(source_file, modem_timestamp_ms, gci_hex)`.

Neighbor resolution (method **R**, `radio_index.csv`) can differ between runs even when `estimates_A.csv` is unchanged.

## Table layout

Each block is titled `Method X — gps_quality=strict` or `Method X — all_rows`.

| Column | Meaning |
|--------|---------|
| First column | Metric name (rows below). |
| Run columns | Short directory name, or `--first-label` / `--second-label`. |
| `Δ (run2−run1)` | Present when both runs have that method file. Numeric: second minus first. Positive score or rate delta means run 2 scored higher. |

**Slices:** `gps_quality=strict` keeps rows where phone truth has accuracy ≤ 10 m. `all_rows` uses every row in that slice’s filter. Strict tables are printed first when the column exists.

Paired-observation rows (`paired:…`) describe both runs together. Those values appear in the **run2** column; run1 shows `—` and **Δ** is `—` (not a per-run difference).

---

## Per-slice summary rows

### attempts

Rows counted toward rates: success, miss, or unavailable. Excludes **excluded** rows (no truth and no scorable estimate).

### successes

Rows with a computed residual (point or ring). Blank `est_lat` with only unavailable/miss does not count.

### misses

Truth present or `lookup_status=miss`, and no residual. Empty estimate with a lookup miss.

### unavailable

`lookup_status=unavailable` (e.g. method C without timing advance). Not counted as a miss.

### excluded

No GPS truth and no `error_m`; omitted from **attempts** and all rates below.

### success_rate

`successes / attempts`. Fraction of samples that produced a scorable estimate.

### no_estimate_rate

`(misses + unavailable) / attempts`. Fraction with no usable estimate.

### score

0–100 composite over **attempts**: each success contributes `exp(-residual_m / 250)`; miss and unavailable contribute 0; then `100 × mean`. Higher is better. Comparable across runs of the **same** method only (C uses ring residual).

### mean_residual_m

Arithmetic mean of residuals over **successes** only. A/B/R: meters from estimate point to GPS. C: meters from GPS distance to tower point **outside** the timing-advance ring (0 if inside ring). Not penalized by misses in this average.

### median_residual_m

Median of residuals over successes. Usually more stable than mean for heavy tails.

### p90_residual_m

90th percentile of residuals over successes. Highlights tail error.

### frac_within_100m

Fraction of **successes** with residual ≤ 100 m.

### frac_within_250m

Fraction of **successes** with residual ≤ 250 m.

### frac_within_500m

Fraction of **successes** with residual ≤ 500 m.

### distinct_cells

Number of distinct `gci_hex` values among non-excluded rows in the slice.

### cells_no_success

Cells (among **distinct_cells**) with no successful estimate in the slice.

### median_per_cell_median_residual_m

Median of per-cell median residuals, counting only cells that had at least one success.

### mean_cell_score

Unweighted mean over cells of `100 × hit_rate_cell × exp(-median_residual_cell / 250)`. Cells with no success contribute 0. One vote per cell (dwell time on one cell does not dominate).

### frac_inside_range

Among successes: fraction where `inside_range` is true. For A/B/R often ~100% when `uncertainty_m` is very large. For C reflects ring vs GPS.

### median_uncertainty_m

Median `uncertainty_m` over successes with that field set. `n/a` when empty (typical for C).

### pci_mismatch_rate_hits

Among rows with `lookup_status` hit or ambiguous: fraction with `pci_mismatch` true.

### match_variant_hits:<name>

Count of hits (hit or ambiguous) with `match_variant` equal to `<name>` (e.g. `exact`, `none`). One table row per variant seen in either run. Integer count, not a rate.

### score_delta_run2_minus_run1

Only when two runs are present: `score` in run 2 minus `score` in run 1. Same as the **Δ** column for **score**, repeated as its own row for clarity.

---

## Paired-observation rows

Computed on observations whose keys appear in **both** runs for that method and slice.

### paired:keys_common

Number of shared `(source_file, modem_timestamp_ms, gci_hex)` keys.

### paired:both_success

Shared keys where both runs produced a residual.

### paired:run2_closer

Shared successes where run 2 residual is more than 1 m **smaller** than run 1 (run 2 closer to truth).

### paired:run2_farther

Shared successes where run 2 residual is more than 1 m **larger** than run 1.

### paired:tie_within_1m

Shared successes where absolute residual difference &lt; 1 m.

### paired:changed_count

`paired:run2_closer + paired:run2_farther` (ties excluded).

### paired:median_delta_run1_minus_run2_m

Median over shared successes of `(run1_residual - run2_residual)`. Positive ⇒ run 2 tends to be closer.

### paired:estimates_gained_run2

Shared keys where run 1 was not a success and run 2 is.

### paired:estimates_lost_run2

Shared keys where run 1 was a success and run 2 is not.

---

## Example: identical A/B/C, new R

If `estimates_A.csv` (and B/C) are byte-identical between runs, every summary row and **Δ** for A/B/C are zero and paired tie counts equal **both_success**. Method **R** may appear only in the second run’s column with no cross-run **Δ** for unpaired methods. That pattern means neighbor resolution added **R** without changing OpenCelliD-based A/B/C on that walk.

Machine-readable output: `--json`. This document matches terminal table row names.