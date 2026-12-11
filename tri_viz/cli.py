"""Command-line interface for the estimates map."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tri_viz.legend import format_legend
from tri_viz.load import load_stops, methods_present, resolve_methods
from tri_viz.serve import serve
from tri_viz.usage_text import TRI_VIZ_EPILOG

DEFAULT_ROOT = Path("approx_outputs")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tri_viz",
        description="Step through an approx_dev_loc run on a street map.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=TRI_VIZ_EPILOG,
    )
    parser.add_argument(
        "run",
        nargs="?",
        type=Path,
        help="Run directory containing estimates_A/B/C/R.csv (default: newest under approx_outputs/)",
    )
    parser.add_argument(
        "--method",
        choices=("A", "B", "C", "R"),
        default=None,
        help="Visualize only this method (default: all present estimate files)",
    )
    parser.add_argument(
        "--stream",
        action="store_true",
        help="Play samples on a timer (this is the default)",
    )
    parser.add_argument(
        "--memory",
        type=int,
        default=1,
        help="How many recent samples stay on the map (default: 1)",
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=None,
        help="Samples per second in stream mode (default: 2)",
    )
    parser.add_argument(
        "-i",
        "--interactive",
        action="store_true",
        help="Advance with space or enter; left arrow goes back",
    )
    return parser


def resolve_mode(
    interactive: bool,
    stream: bool,
    memory: int,
    speed: float | None,
) -> tuple[bool, float, str | None]:
    if interactive and stream:
        raise ValueError("--stream and --interactive cannot be used together")
    if memory < 1:
        raise ValueError("--memory must be >= 1")
    if interactive:
        note = "--speed is ignored in interactive mode" if speed is not None else None
        return True, 0.0, note
    chosen = 2.0 if speed is None else speed
    if chosen <= 0:
        raise ValueError("--speed must be > 0")
    return False, chosen, None


def newest_run(root: Path) -> Path:
    if not root.is_dir():
        raise FileNotFoundError(f"no run directory at {root}")
    candidates: list[Path] = []
    for path in root.iterdir():
        if not path.is_dir():
            continue
        if methods_present(path):
            mt = max((path / f"estimates_{m}.csv").stat().st_mtime for m in methods_present(path))
            candidates.append((mt, path))
    if not candidates:
        raise FileNotFoundError(f"no estimates_{{A,B,C,R}}.csv under {root}")
    return max(candidates, key=lambda item: item[0])[1]


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        interactive, speed, note = resolve_mode(
            args.interactive, args.stream, args.memory, args.speed
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr, flush=True)
        return 2
    if note:
        print(f"note: {note}", file=sys.stderr, flush=True)

    run = args.run
    try:
        if run is None:
            root = DEFAULT_ROOT
            if not root.is_absolute():
                root = (Path.cwd() / root).resolve()
            run = newest_run(root)
        else:
            if not run.is_absolute():
                run = (Path.cwd() / run).resolve()
        method_letters = resolve_methods(run, args.method)
        stops = load_stops(run, method_letters)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr, flush=True)
        return 2

    mode = "interactive" if interactive else "stream"
    print(format_legend(), flush=True)
    print(
        f"tri_viz: {mode}  samples={len(stops)}  memory={args.memory}"
        + ("" if interactive else f"  speed={speed:g}")
        + f"  run={run}",
        flush=True,
    )
    try:
        serve(stops, interactive=interactive, memory=args.memory, speed=speed)
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
