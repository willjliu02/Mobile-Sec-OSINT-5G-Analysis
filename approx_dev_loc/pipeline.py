"""End-to-end pipeline with checkpoint resume."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from approx_dev_loc.attribution import utc_now_iso, write_attribution
from approx_dev_loc.estimate import all_estimates, estimate_a, estimate_b, estimate_c, estimate_r, score_row
from approx_dev_loc.stateful import apply_stateful
from approx_dev_loc.resolve import resolve
from approx_dev_loc.io_util import atomic_write_json, fsync_path, truncate_partial_csv_to_last_newline
from approx_dev_loc.metrics import compute_metrics, compute_metrics_from_paths, write_metrics
from approx_dev_loc.opencellid import (
    default_cache_dir,
    download_mcc,
    is_gzip_file,
    load_mcc_index,
    mcc_paths,
    probe_mcc,
    sha256_file,
)
from approx_dev_loc.output import (
    STATEFUL_METHODS,
    append_observation_estimate_rows,
    estimate_path,
    observation_to_csv_rows,
    stateful_observation_to_csv_rows,
    write_method_estimates,
    write_radio_index,
    write_stateful_estimates,
)
from approx_dev_loc.shutdown import install_handlers, stop_requested, stop_signum
from approx_dev_loc.traces import (
    file_fingerprint,
    load_observations,
    read_observations_jsonl,
    write_observations_jsonl,
)
from approx_dev_loc.gnss import apply_gnss_truth, fixes_per_file, load_gps_fixes
from approx_dev_loc.validate import (
    ValidationError,
    discover_trace_files,
    scan_csv_headers_and_rows,
    validate_checkpoint,
    validate_output_dir,
    validate_token,
)


def obs_key_tuple(ob) -> tuple[str, int | None, str]:
    return ob.obs_key


def obs_key_list(ob) -> list:
    return [ob.source_file, ob.modem_timestamp_ms, ob.gci_hex]


def key_leq(curr: list, prev: list) -> bool:
    curr_filename, curr_timestamp, curr_gci = curr
    prev_filename, prev_timestamp, prev_gci = prev

    if curr_filename != prev_filename:
        return curr_filename < prev_filename

    if curr_timestamp != prev_timestamp:
        if (curr_timestamp is None) or (prev_timestamp is None):
            return False
        return curr_timestamp < prev_timestamp

    return curr_gci <= prev_gci

def clear_run_state(out_dir: Path) -> None:
    for name in (
        "checkpoint.json",
        "observations.jsonl",
        "estimates.csv",
        "estimates.csv.partial",
        "gap_estimates.csv",
        "radio_index.csv",
        "metrics.json",
    ):
        (out_dir / name).unlink(missing_ok=True)
    for method in ("A", "B", "C", "R"):
        (out_dir / f"estimates_{method}.csv").unlink(missing_ok=True)
        (out_dir / f"estimates_{method}.csv.partial").unlink(missing_ok=True)
    for method in STATEFUL_METHODS:
        (out_dir / f"estimates_{method}.csv").unlink(missing_ok=True)
        (out_dir / f"estimates_{method}.csv.partial").unlink(missing_ok=True)


def save_checkpoint(path: Path, state: dict) -> None:
    atomic_write_json(path, state)


def _overlay_gnss_truth_if_present(observations: list, gnss_files: list[Path]) -> None:
    if not gnss_files:
        return
    fixes = load_gps_fixes(gnss_files)
    for path, count in fixes_per_file(gnss_files).items():
        if count == 0:
            print(f"note: {path.name}: no Fix,GPS rows", file=sys.stderr)
    if not fixes:
        names = ", ".join(p.name for p in gnss_files)
        raise ValidationError(f"GnssLogger files yielded no usable Fix,GPS rows: {names}")
    matched = apply_gnss_truth(observations, fixes)
    print(
        f"gnss truth overlay: {matched}/{len(observations)} observations",
        file=sys.stderr,
    )


def fingerprints_match(a: list[dict], b: list[dict]) -> bool:
    if len(a) != len(b):
        return False
    sa = sorted(a, key=lambda x: x["name"])
    sb = sorted(b, key=lambda x: x["name"])
    return sa == sb


def run(
    *,
    traces: Path,
    output: Path,
    token: str | None,
    restart: bool,
    cache: Path | None = None,
) -> int:
    install_handlers()
    ckpt_path = output / "checkpoint.json"
    state: dict = {}
    try:
        return _run_body(
            traces=traces,
            output=output,
            token=token,
            restart=restart,
            cache=cache,
            ckpt_path=ckpt_path,
            state_holder=state,
        )
    except Exception as e:
        if state:
            state["stage"] = "error"
            state["error"] = str(e)
            save_checkpoint(ckpt_path, state)
        raise


def _run_body(
    *,
    traces: Path,
    output: Path,
    token: str | None,
    restart: bool,
    cache: Path | None,
    ckpt_path: Path,
    state_holder: dict,
) -> int:
    validate_output_dir(output)
    csv_files, gnss_files, all_trace_files = discover_trace_files(traces)
    cache_dir = cache or default_cache_dir()
    cache_dir.mkdir(parents=True, exist_ok=True)
    if not os.access(cache_dir, os.W_OK):
        raise ValidationError(f"cache dir not writable: {cache_dir}")

    obs_path = output / "observations.jsonl"
    est_partials = {m: estimate_path(output, m, partial=True) for m in ("A", "B", "C")}
    est_finals = {m: estimate_path(output, m, partial=False) for m in ("A", "B", "C")}
    est_r_final = estimate_path(output, "R", partial=False)
    metrics_path = output / "metrics.json"
    attr_path = output / "ATTRIBUTION.txt"

    ckpt = validate_checkpoint(ckpt_path)
    if restart:
        clear_run_state(output)
        ckpt = None
    elif ckpt and ckpt.get("stage") == "done":
        import sys

        print("Already complete (checkpoint stage=done). Use --restart to recompute.", file=sys.stderr)
        return 0

    fingerprints = [file_fingerprint(p) for p in all_trace_files]
    if ckpt and ckpt.get("stage") != "done":
        old_fp = ckpt.get("trace_fingerprints")
        if old_fp is not None and not fingerprints_match(fingerprints, old_fp):
            raise ValidationError(
                "input CSV fingerprints changed; rerun with --restart to discard prior output"
            )

    mccs, row_errors = scan_csv_headers_and_rows(csv_files)
    if row_errors:
        raise ValidationError("input validation failed:\n" + "\n".join(row_errors[:50]))

    need_download = [
        mcc
        for mcc in sorted(mccs)
        if not is_gzip_file(mcc_paths(cache_dir, mcc)[0])
    ]
    validate_token(token, required=bool(need_download))

    if need_download and token:
        for mcc in need_download:
            probe_mcc(token, mcc)

    state: dict = ckpt or {
        "stage": "init",
        "trace_fingerprints": fingerprints,
        "mccs": sorted(mccs),
        "mcc_sha256": {},
        "last_obs_key": None,
    }
    state_holder.clear()
    state_holder.update(state)
    state = state_holder
    state["trace_fingerprints"] = fingerprints
    state["mccs"] = sorted(mccs)

    stage = state.get("stage", "init")

    # Observations
    observations: list = []
    if stage in ("init", "interrupted", "error") or not obs_path.is_file():
        if stop_requested():
            state["stage"] = "interrupted"
            save_checkpoint(ckpt_path, state)
            return stop_signum() or 130
        observations = load_observations(csv_files)
        _overlay_gnss_truth_if_present(observations, gnss_files)
        write_observations_jsonl(obs_path, observations)
        state["stage"] = "observations"
        save_checkpoint(ckpt_path, state)
        stage = "observations"
    else:
        if obs_path.is_file():
            observations = read_observations_jsonl(obs_path)
        else:
            observations = load_observations(csv_files)
            _overlay_gnss_truth_if_present(observations, gnss_files)
            write_observations_jsonl(obs_path, observations)

    # Download
    sha_map: dict[int, str] = {int(k): v for k, v in (state.get("mcc_sha256") or {}).items()}
    retrieved = state.get("retrieved_utc") or utc_now_iso()
    for mcc in sorted(mccs):
        final_path, partial_path = mcc_paths(cache_dir, mcc)
        if is_gzip_file(final_path):
            sha_map[mcc] = sha256_file(final_path)
            continue
        if not token:
            raise ValidationError(f"MCC {mcc} not cached and no token available")
        resume = partial_path.stat().st_size if partial_path.is_file() else 0
        digest = download_mcc(
            token,
            mcc,
            cache_dir,
            resume_byte=resume,
            stop_flag=stop_requested,
        )
        if stop_requested():
            state["stage"] = "download"
            state["mcc_sha256"] = {str(k): v for k, v in sha_map.items()}
            save_checkpoint(ckpt_path, state)
            return stop_signum() or 130
        if not digest:
            state["stage"] = "download"
            save_checkpoint(ckpt_path, state)
            return stop_signum() or 130
        sha_map[mcc] = digest

    state["mcc_sha256"] = {str(k): v for k, v in sha_map.items()}
    state["retrieved_utc"] = retrieved
    state["stage"] = "download"
    save_checkpoint(ckpt_path, state)

    index = load_mcc_index(cache_dir, mccs)

    radio_table, _resolve_passes = resolve(observations, index)
    write_radio_index(output / "radio_index.csv", radio_table)
    gap_rows: list[dict] = []
    for ob in observations:
        er = estimate_r(radio_table, ob)
        err, inside = score_row(er, ob)
        gap_rows.extend(observation_to_csv_rows(ob, [er], [(err, inside)]))
    write_method_estimates(est_r_final, gap_rows)

    for partial in est_partials.values():
        truncate_partial_csv_to_last_newline(partial)
    last_key = state.get("last_obs_key")

    for ob in observations:
        if last_key is not None and key_leq(obs_key_list(ob), last_key):
            continue
        if stop_requested():
            state["stage"] = "estimate"
            state["last_obs_key"] = last_key
            save_checkpoint(ckpt_path, state)
            return stop_signum() or 130

        estimates = all_estimates(index, ob)
        scored = [score_row(er, ob) for er in estimates]
        rows = observation_to_csv_rows(ob, estimates, scored)
        append_observation_estimate_rows(output, rows, partial=True)
        for partial in est_partials.values():
            fsync_path(partial)
        last_key = obs_key_list(ob)
        state["last_obs_key"] = last_key
        state["stage"] = "estimate"
        save_checkpoint(ckpt_path, state)

    for method in ("A", "B", "C"):
        partial = est_partials[method]
        final = est_finals[method]
        if partial.is_file():
            if final.exists():
                final.unlink()
            shutil.move(partial, final)
        elif not final.is_file():
            final.touch()

    metrics = compute_metrics_from_paths([est_finals[m] for m in ("A", "B", "C")])
    if est_r_final.is_file():
        metrics["gap"] = compute_metrics(est_r_final)

    stateful_metrics: dict[str, dict] = {}
    plus_estimators = {
        "A+": lambda ob: estimate_a(index, ob),
        "B+": lambda ob: estimate_b(index, ob),
        "C+": lambda ob: estimate_c(index, ob),
        "R+": lambda ob: estimate_r(radio_table, ob),
    }
    for plus_method in STATEFUL_METHODS:
        snaps = [plus_estimators[plus_method](ob) for ob in observations]
        stateful_rows = apply_stateful(observations, snaps, plus_method)
        csv_rows: list[dict] = []
        for ob, er in zip(observations, stateful_rows):
            csv_rows.extend(stateful_observation_to_csv_rows(ob, [er]))
        out_path = estimate_path(output, plus_method)
        write_stateful_estimates(out_path, csv_rows)
        stateful_metrics[plus_method] = compute_metrics(out_path)
    if stateful_metrics:
        metrics["stateful"] = stateful_metrics

    write_metrics(metrics_path, metrics)
    write_attribution(
        attr_path,
        mccs=sorted(mccs),
        retrieved_utc=retrieved,
        sha256_by_mcc=sha_map,
    )

    state["stage"] = "done"
    state["last_obs_key"] = last_key
    save_checkpoint(ckpt_path, state)
    return 0