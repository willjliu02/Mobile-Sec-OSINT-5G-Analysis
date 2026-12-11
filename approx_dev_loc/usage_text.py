"""Long-form CLI epilog text (single source for --help)."""

READ_APPROX_OUTPUTS = """
Output files (under --output)
  estimates_A.csv, estimates_B.csv, estimates_C.csv — one row per sample per method.
  estimates_A+.csv … estimates_R+.csv — stateful tracks (see docs/stateful.md).
  estimates_R.csv, radio_index.csv — optional; present when neighbor resolution ran.
  metrics.json, observations.jsonl, checkpoint.json, ATTRIBUTION.txt

Align rows across method files with:
  source_file, modem_timestamp_ms, gci_hex

Estimate columns (full schema: approx_dev_loc/output.py ESTIMATE_FIELDS)
  lookup_status — hit, miss, unavailable, or ambiguous. Blank est_lat = no point estimate.
  est_lat/est_lon — point (A, B, R). C also sets r_min_m/r_max_m (timing-advance ring).
  uncertainty_m — published cell range (A/B/R inside_range); often large on A/B.
  match_note — B: single_cell or cells=…; R: cells=…;sources=…

Scoring vs GPS truth
  gps_quality=strict — phone GPS/GNSS with accuracy_meters <= 10; prefer for evaluation.
  error_m — meters from estimate point to truth (A, B, R).
  Method C: inside_range uses the ring; error_m is still distance to the tower point,
  not ring quality. Judge C with r_min_m/r_max_m vs GPS, not error_m alone.
  inside_range on A/B is often true because uncertainty_m is kilometers — trust error_m.

Methods (one file per letter)
  A — OpenCelliD serving cell.
  B — RSRP-weighted centroid (neighbors with cell id in DB).
  C — LTE timing-advance distance band.
  R — Radio-table centroid (serving + heard PCI); see radio_index.csv source column
      (serving, opencellid, cosite, coheard).

metrics.json
  global and groups — from A+B+C estimate rows.
  gap — same rollup shape for method R.
  stateful — per-plus-file rollups when estimates_{A,B,C,R}+.csv exist.
  Useful keys: method_a_hit_rate, median_error_m_all, frac_within_500m_all.
  Filter groups by gps_quality=strict for tightest truth.

Deeper algorithms: approx_dev_loc/docs/overview.md and methods.md
""".strip()

COMPARE_OUTPUT_HELP = """
Operands:  LEFT  RIGHT  where each is RUN_DIR or RUN_DIR:METHOD (METHOD = A, A+, B, B+, C, C+, R, R+).
  Compare snapshot vs track on one walk:  RUN:A  RUN:A+

  Neither has :     legacy — compare matching methods (A vs A, B vs B, …).
  Both have :       single pair — e.g. girik_post:A girik_post:R
  Left has : only   expand — that method vs every method file on the right
  Right has : only  expand — every method file on the left vs that method

ASCII tables: metric rows, run:METHOD columns, Δ (right − left). Composite score
is the last row, below a second rule line. One table per comparison and slice.

Full metric glossary: approx_dev_loc/docs/compare_metrics.md
Use --json for scripting (--first-label / --second-label rename directories).
""".strip()