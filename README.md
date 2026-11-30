# Mobile-Sec-OSINT-5G-Analysis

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

Documentation: [overview](approx_dev_loc/docs/overview.md) (what the pipeline does) and [methods](approx_dev_loc/docs/methods.md) (lookup and estimators).

**Format the data.** LTE Discovery exports are CSV files, one session per file, in `lte_discovery/mob_sec_lte_discovery_collection/`. You do not build an OpenCelliD file. A free token from [OpenCelliD](https://opencellid.org/) is required the first time a country code in those exports is not already cached.

**Run.** Example:

```bash
python3 -m approx_dev_loc --output ./outputs/cell_loc
```

**Read the output.** `estimates.csv` has one row per observation per method. `est_lat` and `est_lon` are the estimated position; `error_m` is the distance to that row's GPS. `gps_quality` is `strict` only for a GPS fix with accuracy 10 m or better; other fixes are still estimated under `other`. `metrics.json` summarizes hit rate and error percentiles, including the share within 100, 250, and 500 m. OpenCelliD `range` is the published radius used for `inside_range`, not a confidence interval. `ATTRIBUTION.txt` is the license credit because estimates include OpenCelliD coordinates.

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