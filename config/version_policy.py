"""Central compatibility policy for external scientific runtimes."""

from __future__ import annotations

import re


MIN_GROMACS_YEAR = 2020
_GROMACS_VERSION_RE = re.compile(r"GROMACS version:\s*([^\s]+)", re.IGNORECASE)


def extract_gromacs_version(output: str | None) -> str | None:
    """Extract a labelled version without depending on line position or spacing."""
    match = _GROMACS_VERSION_RE.search(output or "")
    return match.group(1) if match else None


def gromacs_release_year(version: str | None) -> int | None:
    """Return the leading calendar release year from a GROMACS version."""
    match = re.match(r"\s*(\d{4})(?:[.\-]|$)", version or "")
    return int(match.group(1)) if match else None


def is_supported_gromacs_version(version: str | None) -> bool:
    """Accept GROMACS 2020+; capability probes choose version-specific options."""
    year = gromacs_release_year(version)
    return bool(year is not None and year >= MIN_GROMACS_YEAR)
