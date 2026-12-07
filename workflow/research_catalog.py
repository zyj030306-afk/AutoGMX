"""Discover portable, completed research conformation manifests by project."""

from __future__ import annotations

from dataclasses import dataclass
import json
from math import isfinite
from pathlib import Path

from analysis.provenance import hash_file_sha256

from .errors import ValidationError
from .research_methods import DataType, METHODS, SAMPLING_CONFORMATION_SOURCES
from .research_sampling_conformation import sampling_description, sampling_method_matches, sampling_prefixes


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
    source_manifest: Path | None = None
    source_role: str = ""
    energy_kind: str = ""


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


def _catalog_coordinate(manifest, record, suffixes):
    source = record["path"]
    if not isinstance(source, str) or not isinstance(record["sha256"], str):
        return None
    coordinate = (manifest.parent / source).resolve()
    if (coordinate.is_relative_to(manifest.parent) and coordinate.suffix.casefold() in suffixes
            and coordinate.is_file()):
        return coordinate
    return None


def verify_sampling_entry(entry, suffixes):
    payload = json.loads(entry.source_manifest.read_text(encoding="utf-8"))
    record = payload["files"][entry.source_role]
    coordinate = _catalog_coordinate(entry.source_manifest, record, suffixes)
    if (coordinate is None or str(coordinate) != entry.binding
            or hash_file_sha256(coordinate) != record["sha256"]):
        raise ValidationError("构象坐标与采样清单不一致。请刷新构象目录。")


def _sampling_entries(manifest, root, label, payload, suffixes):
    metadata, files = payload["metadata"], payload["files"]
    method = metadata.get("method")
    if (payload.get("type") == DataType.SUBSTRATE_ENTRY.value and method == "substrate_entry"
            and metadata.get("entry_confirmed") is True and "bound_substrate" in files):
        role = "bound_substrate"
        coordinate = _catalog_coordinate(manifest, files[role], suffixes)
        if coordinate is not None:
            yield coordinate, ConformationEntry(
                str(coordinate), str(root), f"{label} / 首次入袋帧", METHODS[method].label,
                coordinate.suffix.casefold(), frame=_integer(metadata, "entry_frame"), time=_value(metadata, "entry_time_ps"),
                source_manifest=manifest, source_role=role,
            )
    if payload.get("type") == DataType.REACTION_PRODUCT.value and method == "reaction_product":
        coordinate = _catalog_coordinate(manifest, files["structure"], suffixes)
        if coordinate is not None:
            yield coordinate, ConformationEntry(
                str(coordinate), str(root), f"{label} / 反应产物初始构象", METHODS[method].label,
                coordinate.suffix.casefold(), source_manifest=manifest, source_role="structure",
            )
    for key, (kind, expected, method_label) in SAMPLING_CONFORMATION_SOURCES.items():
        if payload.get("type") != kind.value or not sampling_method_matches(expected, method):
            continue
        for prefix in sampling_prefixes(key, files).values():
            role = f"{prefix}structure"
            if role not in files:
                continue
            coordinate = _catalog_coordinate(manifest, files[role], suffixes)
            if coordinate is None:
                continue
            description, _ = sampling_description(key, prefix, metadata)
            name = " / ".join(part for part in (label, description, "末状态") if part)
            yield coordinate, ConformationEntry(
                str(coordinate), str(root), name, METHODS[method].label if method in METHODS else method_label,
                coordinate.suffix.casefold(), source_manifest=manifest, source_role=role,
            )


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
                if not isinstance(payload, dict) or payload.get("schema_version") != 1:
                    continue
                label = f"{manifest.parent.parent.name} / {manifest.parent.name}"
                if payload.get("type") != DataType.STRUCTURE.value:
                    entries.update(_sampling_entries(manifest, root, label, payload, suffixes))
                    continue
                metadata = payload["metadata"]
                if not isinstance(metadata, dict):
                    continue
                coordinate = _catalog_coordinate(manifest, payload["files"]["structure"], suffixes)
                if coordinate is None:
                    continue
                method = METHODS.get(metadata.get("method"))
                energy = _value(metadata, "relative_energy")
                unit = metadata.get("energy_unit") if energy is not None else ""
                energy_kind = "relative" if energy is not None else ""
                for field, fallback_unit, kind in (("relative_energy_kj_mol", "kJ/mol", "relative"),
                                                   ("affinity_kcal_mol", "kcal/mol", "affinity"),
                                                   ("quantum_energy_kj_mol", "kJ/mol", "quantum")):
                    if energy is None and (candidate := _value(metadata, field)) is not None:
                        energy, unit, energy_kind = candidate, fallback_unit, kind
                entries[manifest] = ConformationEntry(
                    str(manifest), str(root), label,
                    method.label if method else str(metadata.get("method", "")), coordinate.suffix.casefold(),
                    frame=_integer(metadata, "frame_number"), time=_value(metadata, "time_ps"),
                    cluster=_integer(metadata, "cluster_id"), state=_integer(metadata, "state_id"), rank=_integer(metadata, "pose_rank"),
                    energy=energy, energy_unit=unit if isinstance(unit, str) else "",
                    energy_kind=energy_kind,
                )
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, OverflowError):
                continue
    return sorted(entries.values(), key=lambda entry: (entry.project.casefold(), entry.name.casefold()))
