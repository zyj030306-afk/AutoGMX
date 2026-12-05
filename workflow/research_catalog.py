"""Discover portable, completed research conformation manifests by project."""

from __future__ import annotations

from dataclasses import dataclass
import json
from math import isfinite
from pathlib import Path

from .research_methods import DataType, METHODS


@dataclass(frozen=True)
class ConformationEntry:
    binding: str
    project: str
    name: str
    method: str
    suffix: str = ""
    frame: int | None = None
    time: float | None = None
    cluster: int | None = None
    state: int | None = None
    rank: int | None = None
    energy: float | None = None
    energy_unit: str = ""


def _value(payload, key):
    raw = payload.get(key)
    if type(raw) in (float, int):
        try:
            return float(raw) if isfinite(raw) else None
        except OverflowError:
            return None
    return None


def _integer(payload, key):
    value = _value(payload, key)
    return int(value) if value is not None and value.is_integer() and 0 <= value < 2**31 else None


def scan_conformations(roots, suffixes, cancelled=lambda: False):
    """Scan only the standard result layout. Full file hashes are checked on binding."""
    entries = {}
    for root in roots:
        if cancelled():
            break
        root = Path(root).resolve()
        if ".gro" in suffixes:
            from .simulation import DIRECTORIES

            paths = [(root / "05_ions" / "ionized.gro", "加入溶剂和离子后的起始构象")]
            for stage, folder in DIRECTORIES.items():
                prefix = root / folder
                paths.append((prefix / f"{stage}.gro", stage))
                paths.extend((path, f"{stage} · {path.parent.name}") for path in prefix.glob(f"replica_[0-9]*/{stage}.gro"))
            for path, label in paths:
                try:
                    path = path.resolve()
                    if path.is_relative_to(root) and path.is_file() and path.stat().st_size:
                        entries[path] = ConformationEntry(str(path), str(root), label, "常规 MD 阶段结构", ".gro")
                except (OSError, RuntimeError):
                    continue
        for manifest in (root / "tasks").glob("*/attempt-*/result.json"):
            if cancelled():
                return list(entries.values())
            try:
                manifest = manifest.resolve()
                if not manifest.is_relative_to(root) or manifest in entries:
                    continue
                payload = json.loads(manifest.read_text(encoding="utf-8"))
                if not isinstance(payload, dict) or payload.get("schema_version") != 1 or payload.get("type") != DataType.STRUCTURE.value:
                    continue
                source = payload["files"]["structure"]["path"]
                metadata = payload["metadata"]
                if not isinstance(source, str) or not isinstance(metadata, dict):
                    continue
                coordinate = (manifest.parent / source).resolve()
                if (not coordinate.is_relative_to(manifest.parent) or coordinate.suffix.casefold() not in suffixes
                        or not coordinate.is_file()):
                    continue
                method = METHODS.get(metadata.get("method"))
                energy = _value(metadata, "relative_energy")
                unit = metadata.get("energy_unit") if energy is not None else ""
                for field, fallback_unit in (("relative_energy_kj_mol", "kJ/mol"), ("affinity_kcal_mol", "kcal/mol")):
                    if energy is None and (candidate := _value(metadata, field)) is not None:
                        energy, unit = candidate, fallback_unit
                entries[manifest] = ConformationEntry(
                    str(manifest), str(root), f"{manifest.parent.parent.name} / {manifest.parent.name}",
                    method.label if method else str(metadata.get("method", "")), coordinate.suffix.casefold(),
                    frame=_integer(metadata, "frame_number"), time=_value(metadata, "time_ps"),
                    cluster=_integer(metadata, "cluster_id"), state=_integer(metadata, "state_id"), rank=_integer(metadata, "pose_rank"),
                    energy=energy, energy_unit=unit if isinstance(unit, str) else "",
                )
            except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                continue
    return sorted(entries.values(), key=lambda entry: (entry.project.casefold(), entry.name.casefold()))
