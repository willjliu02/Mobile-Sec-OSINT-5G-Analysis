# Compare command — metrics reference

```bash
python3 -m approx_dev_loc.compare  LEFT  RIGHT
```

Each operand is `RUN_DIR` or `RUN_DIR:METHOD` (`METHOD` = `A`, `A+`, `B`, `B+`, `C`, `C+`, `R`, or `R+`). Use paths without extra `:` characters (suffix `:` is only `:METHOD` with a single letter optionally followed by `+`). Compare snapshot vs track on one walk: `RUN:A` vs `RUN:A+`. CSV fields: `python3 -m approx_dev_loc --help`. Estimators: [overview.md](overview.md), [methods.md](methods.md), [stateful.md](stateful.md).

## Operands and modes

| Left | Right | Mode | What gets compared |
|------|-------|------|-------------------|
| `dir` | `dir` | **legacy** | Each method letter on both sides: A↔A, B↔B, …; methods only on one side get a single-column table. |
| `dir:L` | `dir:R` | **single** | One pair: method `L` on the left dir vs method `R` on the right dir (same `dir` allowed). |
| `dir:L` | `dir` | **expand_right** | Method `L` on the left vs **every** `estimates_*.csv` on the right. |
| `dir` | `dir:R` | **expand_left** | Every method on the left vs method `R` on the right. |

Cross-method compares (e.g. `girik_post:A` vs `girik_post:R`) still pair rows on `(source_file, modem_timestamp_ms, gci_hex)` so residuals and `paired:*` rows are meaningful on the same walk.

## Big picture

Use compare to score coverage and accuracy against GPS truth. **Δ (right − left)** is always the second operand minus the first (higher score on the right is a positive Δ).

## Table layout

Each block is titled `=== run1:A vs run2:R — gps_quality=strict ===` (labels are `basename:METHOD`, or `--first-label` / `--second-label` for the directory part).

| Column | Meaning |
|--------|---------|
| `metric` | Row names below (counts, rates, score, residuals, `paired:*`, …). |
| Left / right columns | Summary for that operand’s `estimates_{METHOD}.csv`. |
| `Δ (run2−run1)` | Right minus left when both sides exist. |

**Slices:** `gps_quality=strict` first (accuracy ≤ 10 m), then `all_rows`.

Paired-observation rows (`paired:…`) are properties of the **pair** of columns. They are shown in the **right** column with `—` on the left and `—` in **Δ** (not a difference of two run-level counts).

Other metric rows sit above that block. The composite **score** is always **last**, below a **second horizontal rule**, so it is easy to spot as the single headline number for that table.

---

## Composite score (read this first)

The **score** row is the main summary for a column. It is not the same as **success_rate** or **median_residual_m**.

**Formula** (over every row in the slice that counts as an **attempt**):

\[
\text{score} = 100 \times \frac{1}{\text{attempts}} \sum_i e^{-\text{residual}_i / 250}
\]

Each **success** adds a closeness term between 0 and 1. Each **miss** or **unavailable** adds **0**. So score mixes **coverage** (how often you produce an estimate) with **closeness** (how small residuals are when you do).

**Higher `success_rate` does not always mean higher score.** You can gain many new successes that are still far from GPS; they raise the hit count but each adds only a small \(e^{-\text{residual}/250}\). A column with fewer misses can still score lower if its successful estimates are worse on average than the other column.

**Example (cross-method on the girik walk):** comparing `girik_walk_out:B` to `girik_post_neighbor_resolve:R`, R often shows much higher **success_rate** (more hits, fewer misses) but **lower score** than B. R fills samples B missed (~45 gained estimates), yet **mean_residual_m** and **median_residual_m** on successes are larger for R, and on shared successes R is farther from truth more often than closer (`paired:run2_farther` vs `paired:run2_closer`). B’s mix of many moderate hits plus zeros from misses can beat R’s higher coverage with worse typical error.

**Cross-method compares:** only treat **score** as comparable when both columns use the same kind of residual (point error for A/B/R; ring miss distance for C). Do not rank C’s score against A’s as if they were the same yardstick.

**In the table:** use the **Δ** column on the **score** row for run2−run1 (there is no separate score-delta row).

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

Composite **0–100** headline for the column. See [Composite score (read this first)](#composite-score-read-this-first). Printed **below the second rule line** at the bottom of each table. **Δ** on this row is run2 score minus run1 score. Not comparable across different residual types (e.g. do not read C vs A as a fair race without context).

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