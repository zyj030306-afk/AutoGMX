"""Small process used by the Windows safe-stop integration tests.

The process deliberately has no dependency on AutoGMX.  It records enough
evidence for the tests to distinguish a cooperative CTRL_BREAK from a force
termination and can optionally leave an inherited descendant running.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def _write_marker(path: str | None, **payload: object) -> None:
    if not path:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")


def _signal_number() -> int | None:
    # ``CTRL_BREAK_EVENT`` is the value passed to Popen.send_signal(), while
    # Python exposes the corresponding handler registration as ``SIGBREAK``.
    # Registering handler number 1 (CTRL_BREAK_EVENT) would be accepted as a
    # different signal and the child would be terminated without a marker.
    names = ("SIGBREAK", "SIGINT") if os.name == "nt" else ("SIGINT",)
    for name in names:
        value = getattr(signal, name, None)
        if value is not None:
            return int(value)
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--started-marker", required=True)
    parser.add_argument("--stopped-marker", required=True)
    parser.add_argument("--ignore-signal", action="store_true")
    parser.add_argument("--spawn-child", action="store_true")
    parser.add_argument("--descendant-started-marker")
    parser.add_argument("--descendant-stopped-marker")
    parser.add_argument("--_descendant", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--sleep", type=float, default=3600.0)
    args = parser.parse_args(argv)

    stopped = False

    def on_control_signal(signum: int, _frame: object) -> None:
        nonlocal stopped
        _write_marker(
            args.stopped_marker,
            pid=os.getpid(),
            signal=signum,
            state="IGNORED" if args.ignore_signal else "STOPPED",
        )
        if not args.ignore_signal:
            stopped = True

    signal_number = _signal_number()
    if signal_number is not None:
        try:
            signal.signal(signal_number, on_control_signal)
        except (OSError, ValueError):
            # A platform may expose a numeric CTRL_BREAK constant without
            # allowing it to be installed.  SIGINT remains best effort.
            if signal_number != getattr(signal, "SIGINT", signal_number):
                try:
                    signal.signal(signal.SIGINT, on_control_signal)
                except (OSError, ValueError):
                    pass

    _write_marker(args.started_marker, pid=os.getpid(), ppid=os.getppid(), state="STARTED")

    descendant: subprocess.Popen[bytes] | None = None
    if args.spawn_child and not args._descendant:
        descendant_started = args.descendant_started_marker or (
            args.started_marker + ".descendant.started"
        )
        descendant_stopped = args.descendant_stopped_marker or (
            args.stopped_marker + ".descendant.stopped"
        )
        descendant = subprocess.Popen(
            [
                sys.executable,
                __file__,
                "--started-marker",
                descendant_started,
                "--stopped-marker",
                descendant_stopped,
                "--ignore-signal",
                "--_descendant",
            ],
            cwd=os.getcwd(),
        )

    deadline = time.monotonic() + max(0.1, args.sleep)
    while not stopped and time.monotonic() < deadline:
        time.sleep(0.05)
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised in subprocesses
    raise SystemExit(main())
