"""Desktop and command-line application entry points."""

try:  # Single-sourced from the top-level version.py; fall back if imported oddly.
    from version import __version__
except Exception:  # noqa: BLE001
    __version__ = "0+unknown"
