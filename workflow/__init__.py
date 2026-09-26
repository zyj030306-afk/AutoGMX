"""Core workflow package for AutoGMX."""

try:  # Keep installed packages and source-tree runs on one release identifier.
    from version import __version__
except Exception:  # noqa: BLE001
    __version__ = "0+unknown"
