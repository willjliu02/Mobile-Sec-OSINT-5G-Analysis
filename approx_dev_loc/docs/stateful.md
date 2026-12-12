# Stateful methods (A+, B+, C+, R+)

The stateless methods **A**, **B**, **C**, and **R** each produce one independent snapshot per observation from OpenCelliD and (for B and R) neighbors. **A+**, **B+**, **C+**, and **R+** are separate time filters on those snapshots only. They never read phone `latitude` / `longitude` for placement; GPS is used only to score `error_m` after the plus position is chosen.

See [methods.md](methods.md) for lookup and estimators. Implementation: [stateful.py](../stateful.py).

## What it is

- Each plus method keeps its own track. **B+** does not start from **A**’s point; it filters **B**’s centroid, and so on.
- Tracks reset on a new `source_file` or when the gap between samples exceeds **300 s** (`GAP_RESET_S`).
- Stateless `estimates_A.csv` … `estimates_R.csv` are unchanged. Plus files are extra outputs: `estimates_A+.csv`, etc.
- The radio table and method **R** run before plus tracks; plus output is not fed back into the pipeline.

## How a row is chosen

```mermaid
flowchart TD
  snap[Stateless snapshot] --> gate{Gap or new file?}
  gate -->|yes| reset[Clear track]
  gate -->|no| has{Snapshot has a position?}
  reset --> has
  has -->|no prior track| empty[Empty plus row]
  has -->|miss with history| hold[Coast with decaying speed and accel]
  has -->|fewer than 3 hits| warm[Output the snapshot itself]
  has -->|fourth+ hit| fit[Shift origin, insert point, solve, clamp if needed]
```

| `state_mode` | Meaning |
|--------------|---------|
| `warmup` | First **three** positioned hits in a segment: `est_lat` / `est_lon` match the snapshot. |
| `track` | Fourth and later hits: decayed quadratic fit plus optional jitter clamp. |
| `held` | Snapshot miss/unavailable inside 300 s after a published point: coast from last kinematics. |
| `cold_miss` | No snapshot position and no track history. |

Warmup details:

1. First hit: copy snapshot; store time and ENU position.
2. Second hit (with `dt > 0`): `speed_m_s` ≈ chord distance / `dt` (not yet the polynomial velocity).
3. Third hit: acceleration from the change in those chord speeds; seed the 3×3 normal equations from all three points; published point is still the snapshot.
4. Fourth hit: first row whose position comes from the track solver.

## Decay

Half-life **60 s** (`HALF_LIFE_S`). A sample’s weight at the current time is `0.5 ** (age_s / 60)`:

| Age | Relative weight |
|-----|-----------------|
| 0 s | 1 |
| 60 s | ½ |
| 120 s | ¼ |
| 300 s | ~0.03 |

The filter keeps one 3×3 Gram matrix and east/north right-hand sides. On each track step it:

1. Lets `δ` be seconds since the stored time origin.
2. Scales the system by `0.5 ** (δ / 60)`.
3. Rebases with `T = [[1, 0, 0], [-δ, 1, 0], [0.5δ², -δ, 1]]` so “now” is `u = 0`.
4. Inserts the new snapshot at `φ = [1, 0, 0]`.

That is **O(1)** per row; no list of past points is stored. A gap over 300 s clears the matrix instead of carrying negligible weights.

## Speed and acceleration

Coordinates use a local east/north frame about the first positioned hit of the segment ([geo.py](../geo.py) Earth radius and `cos(lat0)` for longitude).

On a **track** row inside the jitter gate, after the origin shift:

- `speed_m_s` = `|c1|` from the east and north solves combined as `hypot(c1_east, c1_north)`.
- `accel_m_s2` = `|c2|` the same way.

These describe the **cell-estimate track**, not GPS speed.

Warmup rows may show chord-based `speed_m_s` / `accel_m_s2`; those are finite-difference hints, not the polynomial coefficients.

On a **clamped** row (`jitter=1`), speed and acceleration stay at the **previous** published values (not `step / dt`).

On a **held** row: advance `p + v·dt + ½·a·dt²`, then multiply both `v` and `a` by `0.5 ** (dt / 60)`; report the decayed magnitudes.

The **3 m/s²** constant (`A_MAX_M_S2`) appears only in the jitter gate, not as a physical cap on the phone.

Blank or unparseable `captured_time` does not invent a `dt`; the segment resets.

## Jitter gate

Compare the snapshot to the prediction from the last **published** `p`, `v`, `a`:

- Gate = `max(40 m, |v|·dt + ½·3·dt²)` (`GATE_FLOOR_M`, `A_MAX_M_S2`).
- If innovation distance is larger: insert the snapshot at weight `gate / innovation`, move the published point at most **gate** meters toward the snapshot, set `jitter=1`, and **keep** the previous speed and acceleration.
- A sustained new cell can still take over once later samples agree and enter at full weight.

## Hold and C+

On **held** rows:

- `lookup_status` stays the stateless miss/unavailable.
- `uncertainty_m` grows by coast distance + `dt` meters.
- For **C+**, expand the previous timing ring by the coast distance (`r_max_m` up, `r_min_m` down, floored at 0). This is not a new timing-advance measurement.

Hits copy snapshot `uncertainty_m` and **C**/**C+** rings from the stateless row.

**C+** `inside_range` uses the TA ring when `r_max_m` is set. Method **C** scoring is unchanged (uncertainty disk first when present).

## Columns and tooling

Plus CSVs add `speed_m_s`, `accel_m_s2`, `state_mode`. `match_note` appends `state=…;jitter=0|1;cell_change=0|1`. `cell_change` marks a new `gci` but does not reset the track.

- `metrics.json` → `stateful` holds per-plus rollups; `global` and `gap` stay A/B/C and R only.
- `python3 -m approx_dev_loc.compare RUN:A RUN:A+` pairs snapshot vs track on the same observations.
- `python3 -m tri_viz --method A+ RUN` reads `estimates_A+.csv`. Default view loads every `estimates_<method>.csv` in the folder.
- A plus layer is hidden in the map when its base method is loaded and geometry matches (including **C+** ring radii).

Held rows with a coast position still get `error_m`; compare counts them as successes when a point exists. An already-finished run does not gain plus files until `--restart`.

## Where it helps

- One bad OpenCelliD serving point or one-row neighbor glitch while surrounding snapshots agree.
- Short lookup gaps: a hole in A/B/C/R becomes a coast with larger uncertainty instead of no point.
- Slow walks where the database point flickers among nearby cells faster than the walker moves.

## Where it harms

- Real handovers or fast travel lag until later snapshots agree; error vs GPS can worsen briefly.
- First three hits per file (and per 300 s gap) are unsmoothed snapshots.
- Coast can leave the cell or street; uncertainty grows but the point is still scored.
- A cell wrong for many samples is not corrected: after the gate opens, the 60 s half-life favors newer (still wrong) snapshots.
- `speed_m_s` / `accel_m_s2` are not true device motion.
- **C+** lags the tower tied to the ring; held **C+** only expands the previous ring.
- Plus methods are not fused with each other.