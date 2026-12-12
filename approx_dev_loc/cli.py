"""Command-line interface."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from approx_dev_loc.pipeline import run
from approx_dev_loc.usage_text import READ_APPROX_OUTPUTS
from approx_dev_loc.validate import ValidationError

DEFAULT_TRACES = Path("lte_discovery/mob_sec_lte_discovery_collection")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="approx_dev_loc",
        description=(
            "Estimate device location from LTE Discovery CSV traces and OpenCelliD. "
            "Writes per-method estimate CSVs under --output."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=READ_APPROX_OUTPUTS,
    )
    p.add_argument(
        "--traces",
        type=Path,
        default=DEFAULT_TRACES,
        help=f"Directory of LTE Discovery export CSVs (default: {DEFAULT_TRACES})",
    )
    p.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Writable output directory (see epilog for files written)",
    )
    p.add_argument(
        "--cache",
        type=Path,
        default=None,
        help="OpenCelliD MCC gzip cache directory (default: approx_dev_loc/.cache)",
    )
    p.add_argument(
        "--restart",
        action="store_true",
        help="Discard checkpoint and partial outputs in --output and run from scratch",
    )
    p.add_argument(
        "--token-env",
        default="OPENCELLID_TOKEN",
        help="Environment variable holding the OpenCelliD API token (default: OPENCELLID_TOKEN)",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    token = os.environ.get(args.token_env)
    traces = args.traces
    if not traces.is_absolute():
        traces = (Path.cwd() / traces).resolve()
    output = args.output
    if not output.is_absolute():
        output = (Path.cwd() / output).resolve()
    cache = args.cache
    if cache is not None and not cache.is_absolute():
        cache = (Path.cwd() / cache).resolve()

    ckpt = output / "checkpoint.json"
    if ckpt.is_file() and not args.restart:
        import json

        try:
            data = json.loads(ckpt.read_text(encoding="utf-8"))
            stage = data.get("stage")
            if stage and stage not in ("done",):
                print(f"Resuming from checkpoint stage: {stage}", file=sys.stderr)
        except json.JSONDecodeError:
            pass

    try:
        return run(
            traces=traces,
            output=output,
            token=token,
            restart=args.restart,
            cache=cache,
        )
    except ValidationError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except PermissionError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())