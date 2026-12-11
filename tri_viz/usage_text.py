"""Long-form CLI epilog for tri_viz --help."""

TRI_VIZ_EPILOG = """
Input
  Run directory with estimates_A/B/C/R.csv (any subset). One row per sample per file.
  --method limits to a single estimates_{method}.csv.
  Default run: newest directory under approx_outputs/ that has estimate files.

Map legend
  green — GPS truth
  blue — method A point and uncertainty disk
  orange — method B when its point differs from A
  purple — method C ring (r_min_m to r_max_m)
  teal — method R point and uncertainty disk
  line — only one of est_lat / est_lon fixed (horizontal = latitude, vertical = longitude)

Stream mode steps samples by captured_time (earliest first). Large runs load chunks
over HTTP; Ctrl-C stops the server. Map tiles load from the network when open.

How to read estimate CSVs: python3 -m approx_dev_loc --help
""".strip()