"""Frozen GUI entry point (AutoGMX.exe): opens the desktop application."""

from __future__ import annotations

import sys


def main() -> int:
    from app.cli import main as cli_main
    return cli_main(["gui", *sys.argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main())
