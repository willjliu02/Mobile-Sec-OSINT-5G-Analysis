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
    ├── estimates_R.csv          # optional (neighbor resolution)
    ├── estimates_A+.csv … estimates_R+.csv   # stateful tracks (see approx_dev_loc/docs/stateful.md)
    ├── radio_index.csv          # optional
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

**Run the pipeline** (from repo root):

```bash
export OPENCELLID_TOKEN=your_token   # required when a new MCC cache file is needed
python3 -m approx_dev_loc \
  --traces lte_discovery/mob_sec_lte_discovery_collection \
  --output approx_outputs/cell_loc
```

- **`--restart`** — discard checkpoint and outputs in `--output`, run from scratch.
- If `checkpoint.json` has `stage=done`, the command exits without recomputing unless you pass **`--restart`**.

For columns, methods A–C/R, and `metrics.json`, see **`python3 -m approx_dev_loc --help`**.

### Tools

| Command | Purpose |
|--------|---------|
| `python3 -m approx_dev_loc --help` | Pipeline flags and how to read `approx_outputs` |
| `python3 -m approx_dev_loc.compare … --help` | Compare runs or `RUN:METHOD` pairs (see compare_metrics.md) |
| `python3 -m tri_viz --help` | Map viewer; legend and input files |

**Compare runs** (legacy: A↔A, B↔B, …) or **cross-method** (`RUN:METHOD`):

```bash
python3 -m approx_dev_loc.compare \
  approx_outputs/girik_walk_out \
  approx_outputs/girik_walk_out_post_neighbor_resolve

python3 -m approx_dev_loc.compare \
  approx_outputs/girik_walk_out_post_neighbor_resolve:A \
  approx_outputs/girik_walk_out_post_neighbor_resolve:R
```

Operand rules and every table row: [`approx_dev_loc/docs/compare_metrics.md`](approx_dev_loc/docs/compare_metrics.md).

**View a run** (`tri_viz` uses the standard library only; a venv is optional):

```bash
python3 -m tri_viz                              # newest run under approx_outputs/
python3 -m tri_viz approx_outputs/girik_walk_out
python3 -m tri_viz --method R approx_outputs/girik_walk_out_post_neighbor_resolve
python3 -m tri_viz -i                           # advance with space / enter
```

Streaming is default (`--memory`, `--speed`; see `--help`). Ctrl-C stops the server.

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
python3 -m approx_dev_loc.compare --help
python3 -m tri_viz --help
```

## Approximate device location

Documentation: [overview](approx_dev_loc/docs/overview.md), [methods](approx_dev_loc/docs/methods.md), and [stateful](approx_dev_loc/docs/stateful.md) (A+/B+/C+/R+ tracks). Operational how-to for outputs is in **`approx_dev_loc --help`**. Compare snapshot vs track: `python3 -m approx_dev_loc.compare approx_outputs/run:A approx_outputs/run:A+`.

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