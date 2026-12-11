"""Long-form CLI epilog for tri_viz --help."""

TRI_VIZ_EPILOG = """
Input
  Run directory with estimates_<method>.csv files (A, A+, B, R+, etc.). One row per sample per file.
  --method METHOD limits to estimates_METHOD.csv (e.g. A+).
  Default run: newest directory under approx_outputs/ that has estimate files.

Map legend
  green — GPS truth
  blue / sky — method A / A+ (plus shown when it differs from A)
  orange / gold — method B / B+
  purple / lavender — method C / C+ ring (r_min_m to r_max_m)
  teal / mint — method R / R+
  line — only one of est_lat / est_lon fixed (horizontal = latitude, vertical = longitude)

Stream mode steps samples by captured_time (earliest first). Large runs load chunks
over HTTP; Ctrl-C stops the server. Map tiles load from the network when open.

How to read estimate CSVs: python3 -m approx_dev_loc --help
""".strip()