"""Unified installed command entry point."""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="autogmx", description="AutoGMX GROMACS MD Studio")
    parser.add_argument(
        "command", nargs="?", default="gui",
        choices=["gui", "install", "installer", "workflow", "verify", "analyze", "console", "prepared-md"],
    )
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    parsed = parser.parse_args(args)
    if parsed.command == "console":
        from .console import main as console_main
        return console_main(parsed.arguments)
    if parsed.command == "gui":
        from .main import main as gui_main
        return gui_main(parsed.arguments)
    if parsed.command == "prepared-md":
        from workflow.prepared_md import main as prepared_md_main
        return prepared_md_main(parsed.arguments)
    if parsed.command == "analyze":
        # Standalone trajectory analysis shares the GUI backend.
        from analysis.standalone import main as analyze_main
        return analyze_main(parsed.arguments)
    if parsed.command in {"install", "verify"}:
        from install import main as install_main
        forwarded = (["install"] if parsed.command == "install" else ["verify"]) + parsed.arguments
        return install_main(forwarded)
    if parsed.command == "installer":
        from install import main as install_main
        return install_main(parsed.arguments)
    from md_workflow import main as workflow_main
    return workflow_main(parsed.arguments)


if __name__ == "__main__":
    raise SystemExit(main())
