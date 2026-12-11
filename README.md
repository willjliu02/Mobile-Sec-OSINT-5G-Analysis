# Mobile-Sec-OSINT-5G-Analysis

## How to run

Run `python3 -m approx_dev_loc` from the repo root. The three paths below are gitignored (see [.gitignore](.gitignore)); you supply or generate them locally.

```
.
├── lte_discovery/<session>/     # --traces; files only, no subfolders
│   ├── session.csv              # LTE Discovery CSV
│   └── gnss.txt                 # optional GnssLogger
├── approx_dev_loc/.cache/<mcc>.csv.gz
└── approx_outputs/<run>/        # --output
    ├── estimates_A.csv
    ├── estimates_B.csv
    ├── estimates_C.csv
    ├── estimates_R.csv
    ├── radio_index.csv
    ├── metrics.json
    ├── observations.jsonl
    ├── checkpoint.json
    └── ATTRIBUTION.txt
```

### `lte_discovery/`

- **Why ignored:** Field captures (GPS, cell IDs, device/network fields in `richMeasurementJson`). Large, session-specific, not for the public repo.
- **Put here:** One flat folder per session (`--traces`, default `lte_discovery/mob_sec_lte_discovery_collection`). At least one LTE Discovery CSV; optional GnssLogger `.txt` from the same session for scoring truth. CSV header must include `plmn`, `gci`, `tac`, `technology`, `latitude`, `longitude`, `rsrpDbm`, `accuracyMeters`, `capturedTime`, `richMeasurementJson`, `pci`. Naive `capturedTime` is America/New_York. Any other file in the folder is parsed as GnssLogger and must contain `Fix,GPS` rows.
- **Get it from:** Export CSV from the **LTE Discovery** Android app. Optional: **Google Gnss Logger** log from the same walk. Share team copies outside git if needed.

### `approx_dev_loc/.cache/`

- **Why ignored:** Large per-country OpenCelliD dumps, change over time, **CC BY-SA 4.0**; each clone keeps its own snapshot.
- **Put here:** `{mcc}.csv.gz` (one per country code in your traces’ `plmn`, e.g. `310.csv.gz` for US).
- **Get it from:** **Automatic:** `export OPENCELLID_TOKEN=your_token` (free token at [opencellid.org](https://opencellid.org/)); first run downloads missing files. **Manual:** `https://opencellid.org/ocid/downloads?token=TOKEN&type=mcc&file=<mcc>.csv.gz`. A file already in `.cache/` is reused; no token needed then.

### `approx_outputs/`

- **Why ignored:** Derived output (use `--restart` to regenerate); can be large.
- **Put here:** Writable directory for `--output` (e.g. `approx_outputs/cell_loc`). Pipeline writes the files in the tree above.
- **Get it from:** Create the path; the command fills it. Do not hand-edit.

```bash
python3 -m approx_dev_loc \
  --traces lte_discovery/mob_sec_lte_discovery_collection \
  --output approx_outputs/cell_loc
```

Each `estimates_{A,B,C,R}.csv` has one row per sample for that method. Blank `est_lat` is a miss. `error_m` is meters from the GPS. Trust `gps_quality=strict` (accuracy ≤ 10 m). `inside_range` means that error is inside the cell’s published radius. In `metrics.json` → `global`: `method_a_hit_rate`, `median_error_m_all`, `frac_within_500m_all`; `gap` summarizes method R.

### View a run

`tri_viz` opens the per-method estimate CSVs on a street map in the browser. It uses the Python standard library only. A virtual environment is optional and has nothing to install:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m tri_viz
```

From the repo root, without a venv:

```bash
python3 -m tri_viz                              # newest run under approx_outputs/, streaming
python3 -m tri_viz approx_outputs/girik_walk_out
python3 -m tri_viz --memory 8 --speed 2          # keep the last 8 samples, 2 per second
python3 -m tri_viz -i                            # space or enter for the next sample
python3 -m tri_viz --method R approx_outputs/girik_walk_out_post_neighbor_resolve
```

Streaming is the default (`--stream` is the same mode). `--memory` defaults to 1. `--speed` defaults to 2 samples per second and is ignored with `-i`. The map title is that sample's `captured_time` as `MM/DD/YYYY HH:MM:SS`. Samples are stepped in `captured_time` order (earliest first). Large runs load map data in chunks of 100 samples over HTTP; the browser prefetches the next chunk earlier when `--speed` is higher so playback stays smooth. By default every present `estimates_{A,B,C,R}.csv` is loaded; `--method` limits to one file. The method letter comes from the filename, not from grouping rows inside a combined table. In interactive mode the current sample is also on the map as `key: value` lines. Ctrl-C stops the server.

Tiles and the Leaflet script load from the network when the page is open. The same legend is printed in the terminal when the viewer starts:

- green: GPS truth
- blue: method A point and uncertainty disk
- orange: method B when its point differs from A
- purple: method C ring (`r_min_m` to `r_max_m`)
- teal: method R point and uncertainty disk
- line: only one of `est_lat` / `est_lon`. Horizontal means latitude, vertical means longitude, drawn through the truth's other coordinate

#### Whole walk: GPS vs LTE

```bash
python3 -m tri_viz approx_outputs/8ave_to_6ave --walk
python3 -m tri_viz approx_outputs/8ave_to_6ave --walk --gnss lte_discovery/8ave_to_6ave/gnss.txt
```

`--walk` shows the entire session on one static map instead of stepping through it: the full GnssLogger track (every `Fix,GPS` row) as a green line, the GPS position at each LTE sample, and every method's estimates with a dashed line from each estimate to where GPS put the phone at that moment. A panel toggles each method, the error lines, and a line joining each method's estimates in time order; it also shows hits/samples and median error per method. Click any dot for that sample's time, cell, and per-method error. The GnssLogger file is found from the run's `checkpoint.json`; pass `--gnss` (repeatable) to override. Without one, the green path is drawn through the per-sample GPS points instead. The page is written to `<run>/walk.html` and opened in the browser (`--no-open` to skip opening). `--method` still limits which estimate files are loaded.

Run from the repository root. Use `--help` on each command for flags and defaults.

```bash
python3 lte_discovery/lte_discovery_to_hackrf.py --help

python3 hackrf_to_pcap/hackrf_to_pcap.py --help
python3 -m hackrf_to_pcap --help

python3 hackrf_to_pcap/pcap/metadata_pcap.py --help
python3 hackrf_to_pcap/pcap/ssb_pcap.py --help
python3 hackrf_to_pcap/pcap/protocol_pcap.py --help

python3 -m approx_dev_loc --help
python3 -m tri_viz --help
```

## Approximate device location

Documentation: [overview](approx_dev_loc/docs/overview.md) (what the pipeline does) and [methods](approx_dev_loc/docs/methods.md) (lookup and estimators). Setup, token, and how to read the output are in [How to run](#how-to-run).

## HackRF to PCAPNG

Default **protocol** mode runs the **builtin** NumPy decoder (no separate binary). It writes `protocol.pcapng` with a decode summary plus extra UDP frames: sync/MIB attempt fields, `format=not_dissectable` when a stage fails, and `mac-nr` / `pdcp-nr` payloads when a transport block is recovered. PDCP frames leave ciphertext intact and omit the Wireshark cipher-disabled tag so you can add a key under Preferences → Protocols → PDCP-NR.

Example (unobstructed take):

```bash
python3 hackrf_to_pcap/hackrf_to_pcap.py \
  --iq hackrf_data/ashwin_lte_discovery/static/unobstructed/take1/nr_b41_pci473.iq \
  --stdout hackrf_data/ashwin_lte_discovery/static/unobstructed/take1/hackrf_stdout.txt \
  --out outputs/unobstructed_take1 \
  --restart --max-seconds 0.5 --decode-depth mib
```

Passive OTA captures may yield mostly sync and `pbch_crc_fail` records; full call traces are not expected. For an external tool, pass `--decoder /path/to/decoder` and `--decoder-args` placeholders from `--help`.

Tests:

```bash
python3 -m unittest hackrf_to_pcap.tests.test_hackrf_to_pcap -v
python3 -m unittest approx_dev_loc.tests -v
```