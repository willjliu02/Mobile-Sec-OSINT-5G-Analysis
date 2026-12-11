"""PCI and EARFCN radio table and iterative gap fill."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from approx_dev_loc.join import _lookup, _pick_best
from approx_dev_loc.opencellid import CellEntry
from approx_dev_loc.traces import Observation


@dataclass(frozen=True)
class RadioKey:
    plmn: str
    earfcn: int
    pci: int


@dataclass
class CellFix:
    eci: int | None
    tac: int | None
    lat: float | None
    lon: float | None
    range_m: int | None
    samples: int | None
    source: str
    votes: int
    filled_pass: int | None


def _lte_site_id(eci: int) -> int:
    return eci >> 8


def _obs_radio_key(obs: Observation) -> RadioKey | None:
    if obs.technology != "lte" or obs.earfcn is None or not (0 <= obs.pci <= 503):
        return None
    return RadioKey(obs.plmn, obs.earfcn, obs.pci)


def _neighbor_radio_key(obs: Observation, n) -> RadioKey | None:
    if n.earfcn is None or not (0 <= n.pci <= 503):
        return None
    plmn = n.plmn if n.plmn else obs.plmn
    return RadioKey(plmn, n.earfcn, n.pci)


def _bind_serving_keys(observations: list[Observation]) -> dict[RadioKey, CellFix]:
    vote_site: dict[RadioKey, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    vote_eci: dict[RadioKey, dict[tuple[int, int], int]] = defaultdict(lambda: defaultdict(int))
    vote_tac: dict[tuple[int, int], int] = defaultdict(int)

    for ob in observations:
        if ob.technology != "lte":
            continue
        rk = _obs_radio_key(ob)
        if rk is None:
            continue
        site = _lte_site_id(ob.gci)
        vote_site[rk][site] += 1
        vote_eci[rk][(ob.gci, ob.tac)] += 1
        vote_tac[(ob.gci, ob.tac)] += 1

    bound: dict[RadioKey, CellFix] = {}
    for rk, sites in vote_site.items():
        total = sum(sites.values())
        best_site = max(sites.items(), key=lambda kv: kv[1])
        other = total - best_site[1]
        if best_site[1] <= other:
            continue
        site_id = best_site[0]
        eci_votes = {
            eci: v
            for (eci, tac), v in vote_eci[rk].items()
            if _lte_site_id(eci) == site_id
        }
        if not eci_votes:
            continue
        eci = max(eci_votes.items(), key=lambda kv: kv[1])[0]
        tac_candidates = [
            tac for (e, tac), v in vote_eci[rk].items() if e == eci
        ]
        tac = max(set(tac_candidates), key=lambda t: sum(
            v for (e, ta), v in vote_eci[rk].items() if e == eci and ta == t
        ))
        bound[rk] = CellFix(
            eci=eci,
            tac=tac,
            lat=None,
            lon=None,
            range_m=None,
            samples=None,
            source="serving",
            votes=total,
            filled_pass=None,
        )
    return bound


def _fill_opencellid(
    radio: dict[RadioKey, CellFix],
    index: dict[tuple[str, int, int, int, int], list[CellEntry]],
    pass_no: int,
) -> int:
    added = 0
    seen: set[tuple[str, int, int]] = set()
    for rk, fix in list(radio.items()):
        if fix.eci is None or fix.tac is None:
            continue
        sk = (rk.plmn, fix.eci, fix.tac)
        if sk in seen:
            continue
        needs = [f for f in radio.values() if f.eci == fix.eci and f.tac == fix.tac and f.lat is None]
        if not needs:
            seen.add(sk)
            continue
        seen.add(sk)
        mcc = int(rk.plmn[:3])
        mnc = int(rk.plmn[3:])
        entries = _lookup(index, "LTE", mcc, mnc, fix.tac, fix.eci)
        if not entries:
            continue
        ent = _pick_best(entries)
        for other_rk, f in radio.items():
            if other_rk.plmn != rk.plmn:
                continue
            if f.eci == fix.eci and f.tac == fix.tac and f.lat is None:
                _apply_coords(f, ent, "opencellid", pass_no)
                added += 1
    return added


def _apply_coords(
    fix: CellFix,
    ent: CellEntry,
    source: str,
    pass_no: int,
) -> None:
    if fix.lat is not None:
        return
    fix.lat = ent.lat
    fix.lon = ent.lon
    fix.range_m = ent.range_m
    fix.samples = ent.samples
    fix.source = source
    fix.filled_pass = pass_no


def _fill_cosite(radio: dict[RadioKey, CellFix], pass_no: int) -> int:
    by_site: dict[tuple[str, int], list[CellFix]] = defaultdict(list)
    for rk, fix in radio.items():
        if fix.eci is None:
            continue
        by_site[(rk.plmn, _lte_site_id(fix.eci))].append(fix)

    added = 0
    for (_plmn, _site), fixes in by_site.items():
        donors = [f for f in fixes if f.source == "opencellid" and f.lat is not None]
        if not donors:
            continue
        donor = max(donors, key=lambda f: f.samples or 0)
        for fix in fixes:
            if fix.lat is not None:
                continue
            fix.lat = donor.lat
            fix.lon = donor.lon
            fix.range_m = donor.range_m
            fix.samples = donor.samples
            fix.source = "cosite"
            fix.filled_pass = pass_no
            added += 1
    return added


def _site_for_key(
    radio: dict[RadioKey, CellFix], rk: RadioKey
) -> tuple[str, int] | None:
    fix = radio.get(rk)
    if fix is None or fix.eci is None:
        return None
    return (rk.plmn, _lte_site_id(fix.eci))


def _keys_on_observation(ob: Observation) -> list[RadioKey]:
    keys: list[RadioKey] = []
    sr = _obs_radio_key(ob)
    if sr:
        keys.append(sr)
    for n in ob.heard:
        if n.technology.lower() != "lte":
            continue
        nk = _neighbor_radio_key(ob, n)
        if nk:
            keys.append(nk)
    return keys


def _fill_coheard(
    observations: list[Observation],
    radio: dict[RadioKey, CellFix],
    pass_no: int,
) -> int:
    hear_context: dict[RadioKey, list[set[tuple[str, int]]]] = defaultdict(list)

    for ob in observations:
        if ob.technology != "lte":
            continue
        keys_on_obs = _keys_on_observation(ob)
        for k in keys_on_obs:
            others = [j for j in keys_on_obs if j != k]
            sites = {_site_for_key(radio, j) for j in others}
            sites.discard(None)
            hear_context[k].append(sites)

    added = 0
    for rk, contexts in hear_context.items():
        fix = radio.get(rk)
        if fix is not None and fix.lat is not None:
            continue
        if not contexts:
            continue
        global_sites: set[tuple[str, int]] | None = None
        for ctx in contexts:
            if not ctx:
                global_sites = None
                break
            if len(ctx) != 1:
                global_sites = None
                break
            site = next(iter(ctx))
            if global_sites is None:
                global_sites = {site}
            elif global_sites != {site}:
                global_sites = None
                break
        if not global_sites or len(global_sites) != 1:
            continue
        plmn, site_id = next(iter(global_sites))
        donor_fix: CellFix | None = None
        for other_rk, fix in radio.items():
            if other_rk.plmn != plmn:
                continue
            if fix.eci is None or _lte_site_id(fix.eci) != site_id:
                continue
            if fix.source != "opencellid" or fix.lat is None:
                continue
            if donor_fix is None or (fix.samples or 0) > (donor_fix.samples or 0):
                donor_fix = fix
        if donor_fix is None or donor_fix.lat is None:
            continue
        if rk not in radio:
            radio[rk] = CellFix(
                eci=None,
                tac=None,
                lat=None,
                lon=None,
                range_m=None,
                samples=None,
                source="coheard",
                votes=0,
                filled_pass=None,
            )
        fix = radio[rk]
        if fix.lat is not None:
            continue
        fix.lat = donor_fix.lat
        fix.lon = donor_fix.lon
        fix.range_m = donor_fix.range_m
        fix.samples = donor_fix.samples
        fix.source = "coheard"
        fix.filled_pass = pass_no
        added += 1
    return added


def resolve(
    observations: list[Observation],
    index: dict[tuple[str, int, int, int, int], list[CellEntry]],
) -> tuple[dict[RadioKey, CellFix], int]:
    radio = _bind_serving_keys(observations)
    pass_no = 0
    while True:
        pass_no += 1
        n = 0
        n += _fill_opencellid(radio, index, pass_no)
        n += _fill_cosite(radio, pass_no)
        n += _fill_coheard(observations, radio, pass_no)
        if n == 0:
            break
    return radio, pass_no