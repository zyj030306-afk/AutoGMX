"""Typed provenance for primary EDR and descriptive XVG thermodynamics.

``gmx energy`` prints summary statistics calculated from the binary EDR.  The
XVG it writes is a time-series export used for plotting and has a different
statistical meaning.  Keeping the two records separate prevents a report from
silently presenting an XVG mean as EDR full precision.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
import math
import re
from typing import Any, Mapping


@dataclass(frozen=True)
class PrimaryThermodynamicStatistics:
    """Statistics printed by ``gmx energy`` from the EDR evidence."""

    term: str
    average: float | None
    error_estimate: float | None
    rmsd: float | None
    total_drift: float | None
    unit: str | None = None
    unit_source: str = "not_recorded"
    source: str = "gmx_energy_edr"
    raw_evidence: str = ""

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["type"] = "PrimaryThermodynamicStatistics"
        return value


@dataclass(frozen=True)
class TimeSeriesDescriptiveStatistics:
    """Descriptive statistics calculated from the exported XVG series."""

    source: str = "python_xvg_approximation"
    statistic_kind: str = "descriptive"
    values_are_edr_full_precision: bool = False

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["type"] = "TimeSeriesDescriptiveStatistics"
        return value


_HEADER = re.compile(
    r"Energy\s+Average\s+Err\.?Est\.?\s+RMSD\s+Tot[- ]?Drift",
    re.IGNORECASE,
)
_FLOAT = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?"


def canonical_energy_term_name(name: str) -> str:
    """Normalize documented GROMACS spelling aliases for exact term matching."""

    normalized = re.sub(r"[^a-z0-9]+", "", str(name or "").casefold())
    aliases = {
        "totalenergy": "total_energy",
        "potentialenergy": "potential_energy",
        "kineticen": "kinetic_energy",
        "kineticenergy": "kinetic_energy",
        "conserveden": "conserved_energy",
        "conservedenergy": "conserved_energy",
    }
    if normalized in aliases:
        return aliases[normalized]
    return normalized


def _number(value: str) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def parse_gmx_energy_statistics(
    text: str,
    *,
    term: str | None = None,
    unit: str | None = None,
) -> dict[str, Any] | None:
    """Parse one ``gmx energy`` summary row into a primary-statistics record.

    GROMACS has used both ``Err.Est.`` and ``Err.Est`` in its table headers and
    aligns values with variable whitespace.  The parser therefore locates the
    header and then matches the requested term at the beginning of a subsequent
    row instead of relying on fixed columns.  ``None`` means that no complete
    evidence row was found; callers must then record an XVG approximation.
    """

    raw = str(text or "").replace("\r", "")
    lines = raw.splitlines()
    header_index = next((i for i, line in enumerate(lines) if _HEADER.search(line)), None)
    if header_index is None:
        return None
    wanted = canonical_energy_term_name(term) if term else ""
    row_re = re.compile(
        rf"^\s*(?P<name>.+?)\s+(?P<average>{_FLOAT})\s+(?P<err>{_FLOAT})\s+(?P<rmsd>{_FLOAT})\s+(?P<drift>{_FLOAT})(?:\s+(?P<unit>\([^()\r\n]+\)))?\s*$"
    )
    for line in lines[header_index + 1 :]:
        match = row_re.match(line)
        if match is None:
            continue
        name = str(match.group("name")).strip()
        if wanted and canonical_energy_term_name(name) != wanted:
            continue
        values = {
            "average": _number(match.group("average")),
            "error_estimate": _number(match.group("err")),
            "rmsd": _number(match.group("rmsd")),
            "total_drift": _number(match.group("drift")),
        }
        if any(value is None for value in values.values()):
            continue
        raw_unit = match.group("unit")
        actual_unit = (
            str(raw_unit).strip()[1:-1].strip()
            if raw_unit else None
        )
        effective_unit = actual_unit or (str(unit).strip() if unit else None)
        unit_source = (
            "gmx_energy_stdout" if actual_unit else
            "term_definition_fallback" if effective_unit else
            "not_recorded"
        )
        return PrimaryThermodynamicStatistics(
            term=name,
            unit=effective_unit,
            unit_source=unit_source,
            raw_evidence=line.strip(),
            **values,
        ).to_dict()
    return None


def parse_gmx_energy_output(
    text: str,
    *,
    term: str | None = None,
    unit: str | None = None,
) -> dict[str, Any] | None:
    """Backward/ergonomic alias for :func:`parse_gmx_energy_statistics`."""

    return parse_gmx_energy_statistics(text, term=term, unit=unit)


__all__ = [
    "PrimaryThermodynamicStatistics",
    "TimeSeriesDescriptiveStatistics",
    "canonical_energy_term_name",
    "parse_gmx_energy_statistics",
    "parse_gmx_energy_output",
]
