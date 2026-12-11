"""Load, dedupe, and serialize LTE Discovery observations."""
from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from approx_dev_loc.keys import parse_gci_hex, parse_plmn, technology_to_radio


def _valid_pci(pci: int | None) -> bool:
    return pci is not None and 0 <= pci <= 503


def _valid_earfcn(arfcn: object) -> int | None:
    if arfcn is None or arfcn == "":
        return None
    try:
        v = int(arfcn)
    except (TypeError, ValueError):
        return None
    if v < 0 or v == 2147483648 or v == -2147483648:
        return None
    return v


@dataclass
class NeighborObs:
    plmn: str
    pci: int
    technology: str
    gci: int | None = None
    tac: int = 0
    rsrp_dbm: float | None = None
    earfcn: int | None = None


@dataclass
class Observation:
    source_file: str
    line_no: int
    captured_time: str
    technology: str
    radio: str
    mcc: int
    mnc: int
    plmn: str
    gci: int
    gci_hex: str
    tac: int
    pci: int
    rsrp_dbm: float | None
    latitude: float
    longitude: float
    accuracy_meters: float | None
    location_provider: str
    sample_freshness_ms: int | None
    modem_timestamp_ms: int | None
    timing_advance: int | None
    neighbors: list[NeighborObs] = field(default_factory=list)
    earfcn: int | None = None
    heard: list[NeighborObs] = field(default_factory=list)

    @property
    def obs_key(self) -> tuple[str, int | None, str]:
        return (self.source_file, self.modem_timestamp_ms, self.gci_hex)

    def to_json(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))

    @classmethod
    def from_json(cls, raw: str) -> Observation:
        data = json.loads(raw)
        neighbors = [NeighborObs(**n) for n in data.pop("neighbors", [])]
        heard = [NeighborObs(**n) for n in data.pop("heard", [])]
        return cls(neighbors=neighbors, heard=heard, **data)


def _parse_rich_json(text: str) -> dict:
    if not text or not text.strip():
        return {}
    return json.loads(text)


def _find_timing_advance(obj: object) -> int | None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = k.lower()
            if kl in ("timing_advance", "timingadvance", "ta") and isinstance(v, int):
                return v
            if kl in ("timing_advance", "timingadvance") and isinstance(v, (int, float)):
                return int(v)
            found = _find_timing_advance(v)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_timing_advance(item)
            if found is not None:
                return found
    return None


def _neighbor_plmn(cell: dict) -> str:
    plmn = str(cell.get("plmn") or "")
    if not plmn:
        mcc = cell.get("mcc")
        mnc = cell.get("mnc")
        if mcc is not None and mnc is not None:
            plmn = f"{int(mcc):03d}{int(mnc):03d}"
    return plmn


def _rsrp_from_cell(cell: dict) -> float | None:
    rsrp = cell.get("rsrp_dbm") or cell.get("dbm")
    return float(rsrp) if rsrp is not None and str(rsrp) != "" else None


def _heard_from_cell(cell: dict, default_tech: str) -> NeighborObs | None:
    earfcn = _valid_earfcn(cell.get("arfcn"))
    try:
        pci = int(cell.get("pci"))
    except (TypeError, ValueError):
        return None
    if earfcn is None or not _valid_pci(pci):
        return None
    tech = str(cell.get("generation") or cell.get("radio_type") or default_tech)
    gci_raw = cell.get("cell_id") or cell.get("gci")
    gci = None
    tac = 0
    if gci_raw:
        try:
            gci = parse_gci_hex(str(gci_raw))
            tac = int(cell.get("tac") or cell.get("area_code") or 0)
        except (ValueError, TypeError):
            gci = None
    return NeighborObs(
        _neighbor_plmn(cell),
        pci,
        tech,
        gci=gci,
        tac=tac,
        rsrp_dbm=_rsrp_from_cell(cell),
        earfcn=earfcn,
    )


def _neighbor_from_cell(cell: dict, default_tech: str) -> NeighborObs | None:
    gci_raw = cell.get("cell_id") or cell.get("gci")
    if not gci_raw:
        return None
    try:
        gci = parse_gci_hex(str(gci_raw))
        tac = int(cell.get("tac") or cell.get("area_code") or 0)
        pci = int(cell.get("pci") or 0)
        tech = str(cell.get("generation") or cell.get("radio_type") or default_tech)
        earfcn = _valid_earfcn(cell.get("arfcn"))
        return NeighborObs(
            _neighbor_plmn(cell),
            pci,
            tech,
            gci=gci,
            tac=tac,
            rsrp_dbm=_rsrp_from_cell(cell),
            earfcn=earfcn,
        )
    except (ValueError, TypeError):
        return None


def _serving_earfcn(rich: dict, gci_hex: str) -> int | None:
    want = gci_hex.strip().lower().removeprefix("0x")
    for sc in rich.get("serving_cells") or []:
        cid = str(sc.get("cell_id") or sc.get("gci") or "").strip().lower().removeprefix("0x")
        if cid and want and cid == want:
            return _valid_earfcn(sc.get("arfcn"))
    return None


def parse_row(path: Path, line_no: int, row: dict) -> Observation:
    rich = _parse_rich_json(row.get("richMeasurementJson") or "")
    loc_q = rich.get("location_quality") or {}
    cap = rich.get("capture_context") or {}
    obs = rich.get("serving_observation") or rich.get("flat_record_fields", {}).get(
        "observation", {}
    )
    modem_ts = obs.get("modem_timestamp_ms")
    if modem_ts is None:
        serving = rich.get("serving_cells") or []
        if serving:
            modem_ts = serving[0].get("modem_timestamp_ms")

    mcc, mnc = parse_plmn(row["plmn"])
    gci_hex = row["gci"].strip()
    gci = parse_gci_hex(gci_hex)
    tech = row["technology"].strip().lower()
    neighbors: list[NeighborObs] = []
    heard: list[NeighborObs] = []
    for nc in rich.get("neighbor_cells") or []:
        h = _heard_from_cell(nc, tech)
        if h:
            heard.append(h)
        n = _neighbor_from_cell(nc, tech)
        if n:
            neighbors.append(n)

    rsrp_raw = row.get("rsrpDbm")
    rsrp = float(rsrp_raw) if rsrp_raw not in (None, "") else None
    acc_raw = row.get("accuracyMeters")
    acc = float(acc_raw) if acc_raw not in (None, "") else None

    return Observation(
        source_file=path.name,
        line_no=line_no,
        captured_time=row.get("capturedTime") or "",
        technology=tech,
        radio=technology_to_radio(tech),
        mcc=mcc,
        mnc=mnc,
        plmn=row["plmn"].strip(),
        gci=gci,
        gci_hex=gci_hex.lower(),
        tac=int(row["tac"] or 0),
        pci=int(row["pci"] or 0),
        rsrp_dbm=rsrp,
        latitude=float(row["latitude"] or 0),
        longitude=float(row["longitude"] or 0),
        accuracy_meters=acc,
        location_provider=str(loc_q.get("provider") or ""),
        sample_freshness_ms=int(cap["sample_freshness_ms"])
        if cap.get("sample_freshness_ms") is not None
        else None,
        modem_timestamp_ms=int(modem_ts) if modem_ts is not None else None,
        timing_advance=_find_timing_advance(rich),
        neighbors=neighbors,
        earfcn=_serving_earfcn(rich, gci_hex),
        heard=heard,
    )


def file_fingerprint(path: Path) -> dict:
    st = path.stat()
    return {"path": str(path.resolve()), "name": path.name, "size": st.st_size, "mtime": st.st_mtime}


def load_observations(files: list[Path]) -> list[Observation]:
    raw: list[Observation] = []
    for path in files:
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for line_no, row in enumerate(reader, start=2):
                raw.append(parse_row(path, line_no, row))

    groups: dict[tuple[str, int | None, str], list[Observation]] = {}
    for ob in raw:
        groups.setdefault(ob.obs_key, []).append(ob)

    deduped: list[Observation] = []
    for items in groups.values():
        gps_items = [o for o in items if o.location_provider == "gps"]
        if gps_items:
            deduped.append(min(gps_items, key=lambda o: o.line_no))
        else:
            deduped.append(
                min(
                    items,
                    key=lambda o: (
                        o.sample_freshness_ms if o.sample_freshness_ms is not None else 10**9,
                        o.line_no,
                    ),
                )
            )
    deduped.sort(key=lambda o: (o.source_file, o.captured_time, o.line_no))
    return deduped


def write_observations_jsonl(path: Path, observations: list[Observation]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for ob in observations:
            f.write(ob.to_json() + "\n")


def read_observations_jsonl(path: Path) -> list[Observation]:
    out: list[Observation] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(Observation.from_json(line))
    return out