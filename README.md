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
    ├── estimates.csv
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

`estimates.csv` has 3 rows per sample (`method` A/B/C). Blank `est_lat` is a miss. `error_m` is meters from the GPS. Trust `gps_quality=strict` (accuracy ≤ 10 m). `inside_range` means that error is inside the cell’s published radius. In `metrics.json` → `global`: `method_a_hit_rate`, `median_error_m_all`, `frac_within_500m_all`.

Run from the repository root. Use `--help` on each command for flags and defaults.

```bash
python3 lte_discovery/lte_discovery_to_hackrf.py --help

python3 hackrf_to_pcap/hackrf_to_pcap.py --help
python3 -m hackrf_to_pcap --help

python3 hackrf_to_pcap/pcap/metadata_pcap.py --help
python3 hackrf_to_pcap/pcap/ssb_pcap.py --help
python3 hackrf_to_pcap/pcap/protocol_pcap.py --help

python3 -m approx_dev_loc --help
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