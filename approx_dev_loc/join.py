"""Match observations to OpenCelliD entries."""
from __future__ import annotations

from dataclasses import dataclass

from approx_dev_loc.keys import lte_cell_low8, split_gnb_id, technology_to_radio
from approx_dev_loc.opencellid import CellEntry
from approx_dev_loc.traces import NeighborObs, Observation


@dataclass
class MatchResult:
    status: str  # hit, miss, ambiguous
    match_variant: str
    entry: CellEntry | None
    candidate_count: int
    pci_mismatch: bool


def _pick_best(candidates: list[CellEntry]) -> CellEntry:
    return max(candidates, key=lambda e: e.samples)


def _lookup(
    index: dict[tuple[str, int, int, int, int], list[CellEntry]],
    radio: str,
    mcc: int,
    net: int,
    area: int,
    cell: int,
) -> list[CellEntry]:
    return index.get((radio.upper(), mcc, net, area, cell), [])


def match_observation(
    index: dict[tuple[str, int, int, int, int], list[CellEntry]],
    obs: Observation,
) -> MatchResult:
    attempts: list[tuple[str, list[CellEntry]]] = []

    exact = _lookup(index, obs.radio, obs.mcc, obs.mnc, obs.tac, obs.gci)
    if exact:
        attempts.append(("exact", exact))

    no_area: list[CellEntry] = []
    for key, entries in index.items():
        radio, mcc, net, _area, cell = key
        if radio == obs.radio and mcc == obs.mcc and net == obs.mnc and cell == obs.gci:
            no_area.extend(entries)
    if len(no_area) == 1:
        attempts.append(("no_area", no_area))

    alt_radio = "LTE" if obs.radio == "NR" else "NR"
    alt = _lookup(index, alt_radio, obs.mcc, obs.mnc, obs.tac, obs.gci)
    if alt:
        attempts.append(("alt_radio", alt))

    if obs.radio == "NR":
        for bits in range(22, 33):
            gnb = split_gnb_id(obs.gci, bits)
            part = _lookup(index, "NR", obs.mcc, obs.mnc, obs.tac, gnb)
            if part:
                best = _pick_best(part)
                if best.unit is None or best.unit == obs.pci:
                    attempts.append((f"gnb_{bits}", part))
    else:
        low8 = lte_cell_low8(obs.gci)
        part = _lookup(index, "LTE", obs.mcc, obs.mnc, obs.tac, low8)
        if part:
            best = _pick_best(part)
            if best.unit is None or best.unit == obs.pci:
                attempts.append(("lte_low8", part))

    if not attempts:
        return MatchResult("miss", "none", None, 0, False)

    variant, cands = attempts[0]
    entry = _pick_best(cands)
    pci_mismatch = entry.unit is not None and entry.unit != obs.pci
    if len(cands) > 1 and variant == "exact":
        return MatchResult("ambiguous", variant, entry, len(cands), pci_mismatch)
    return MatchResult("hit", variant, entry, len(cands), pci_mismatch)


def match_neighbor(
    index: dict[tuple[str, int, int, int, int], list[CellEntry]],
    n: NeighborObs,
    mcc: int,
    mnc: int,
) -> CellEntry | None:
    try:
        radio = technology_to_radio(n.technology)
    except ValueError:
        radio = "LTE"
    exact = _lookup(index, radio, mcc, mnc, n.tac, n.gci)
    if exact:
        return _pick_best(exact)
    return None