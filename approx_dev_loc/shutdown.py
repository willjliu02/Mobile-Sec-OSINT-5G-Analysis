"""Cooperative shutdown on SIGINT/SIGTERM."""
from __future__ import annotations

import signal

_stop_requested = False
_signum: int | None = None


def request_stop(signum: int) -> None:
    global _stop_requested, _signum
    if _stop_requested:
        raise SystemExit(128 + signum)
    _stop_requested = True
    _signum = signum


def stop_requested() -> bool:
    return _stop_requested


def stop_signum() -> int | None:
    return _signum


def reset_stop_state() -> None:
    global _stop_requested, _signum
    _stop_requested = False
    _signum = None


def install_handlers() -> None:
    def handler(signum, _frame):
        request_stop(signum)

    signal.signal(signal.SIGINT, handler)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handler)