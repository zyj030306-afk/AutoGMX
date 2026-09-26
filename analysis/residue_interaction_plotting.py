"""Auditable outputs and plots for selected-residue interactions.

The numerical core stores canonical distances in nanometres.  This module
never recomputes geometry: Angstrom CSV fields and axes are derived from the
same nanometre values with the exact factor ten.  Its cache signature includes
only scientific inputs, selected stable residue keys/atoms, thresholds, and
the state-aware chemistry contract;
VMD display state is deliberately absent.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
from itertools import combinations
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from typing import Callable, Mapping, Sequence
from uuid import uuid4

import numpy as np

from analysis.plotting import _publication_style, _save_figure
from analysis.residue_interactions import (
    INTERACTION_ANALYSIS_REVISION,
    MAX_INDIVIDUAL_PAIR_PLOTS,
    ResidueInteractionRequest,
    ResidueInteractionResult,
    analyze_selected_residue_interactions,
    build_selected_pairs,
)
from workflow.checkpoint import output_fingerprints
from workflow.errors import ValidationError, WorkflowCancelled


ProgressCallback = Callable[[str, int, int], None]
CancelledCallback = Callable[[], bool]

INTERACTION_OUTPUT_SCHEMA_VERSION = 2
COMPLETE_STATUS = "complete"
PARTIAL_PLOT_STATUS = "numeric_complete_plots_partial"
PENDING_PLOT_STATUS = "numeric_complete_pending_plots"
MANIFEST_NAME = "interaction_manifest.json"
REPORT_NAME = "SELECTED_RESIDUE_INTERACTION_REPORT.md"
_PROMOTION_RETRY_DELAYS = (0.025, 0.05, 0.1, 0.2, 0.4, 0.8)

PAIR_TIMESERIES_COLUMNS = (
    "pair_key",
    "first_key",
    "first_label",
    "second_key",
    "second_label",
    "frame_index",
    "frame_number",
    "time_ps",
    "time_ns",
    "com_distance_nm",
    "com_distance_angstrom",
    "minimum_distance_nm",
    "minimum_distance_angstrom",
    "contact",
    "hydrogen_bond_status",
    "hydrogen_bond_count",
)
PAIR_SUMMARY_COLUMNS = (
    "pair_key",
    "first_key",
    "first_label",
    "second_key",
    "second_label",
    "frame_count",
    "finite_count",
    "mean_minimum_distance_nm",
    "mean_minimum_distance_angstrom",
    "std_minimum_distance_nm",
    "std_minimum_distance_angstrom",
    "minimum_distance_nm",
    "minimum_distance_angstrom",
    "maximum_distance_nm",
    "maximum_distance_angstrom",
    "contact_occupancy",
    "hydrogen_bond_status",
    "hydrogen_bond_occupancy",
    "contact_cutoff_nm",
    "hbond_distance_cutoff_nm",
    "hbond_angle_cutoff_deg",
)
HYDROGEN_BOND_COLUMNS = (
    "pair_key",
    "frame_index",
    "frame_number",
    "time_ps",
    "time_ns",
    "donor_residue_key",
    "donor_atom_index",
    "donor_atom_name",
    "hydrogen_atom_index",
    "hydrogen_atom_name",
    "acceptor_residue_key",
    "acceptor_atom_index",
    "acceptor_atom_name",
    "distance_nm",
    "distance_angstrom",
    "angle_deg",
)

_FORMATS = (".svg", ".pdf", ".tiff", ".png")
_DISTANCE_RELATIONSHIPS = (
    ("com_distance_nm", "com_distance_angstrom"),
    ("minimum_distance_nm", "minimum_distance_angstrom"),
)
_SUMMARY_DISTANCE_RELATIONSHIPS = (
    ("mean_minimum_distance_nm", "mean_minimum_distance_angstrom"),
    ("std_minimum_distance_nm", "std_minimum_distance_angstrom"),
    ("minimum_distance_nm", "minimum_distance_angstrom"),
    ("maximum_distance_nm", "maximum_distance_angstrom"),
)


def safe_pair_name(value: object) -> str:
    """Return a deterministic Windows-safe directory name for a stable pair."""

    text = str(value).strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip(" ._-")
    return cleaned or "pair"


def _check_cancelled(cancelled: CancelledCallback | None) -> None:
    if cancelled is not None and cancelled():
        raise WorkflowCancelled("所选残基相互作用输出已安全停止。")


def _short_atomic_temporary(path: Path) -> Path:
    """Create a short same-directory temporary file for Windows-safe replace."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, raw_path = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    os.close(descriptor)
    return Path(raw_path)


def _atomic_text(path: Path, text: str) -> Path:
    path = Path(path)
    temporary = _short_atomic_temporary(path)
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _atomic_json(path: Path, payload: Mapping[str, object]) -> Path:
    return _atomic_text(
        path,
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n",
    )


def _csv_scalar(value: object) -> object:
    if value is None:
        return ""
    if isinstance(value, (float, np.floating)) and not math.isfinite(float(value)):
        return ""
    return value


def _write_csv_atomic(
    path: Path,
    columns: Sequence[str],
    rows: Sequence[Mapping[str, object]],
) -> Path:
    path = Path(path)
    temporary = _short_atomic_temporary(path)
    try:
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({column: _csv_scalar(row.get(column)) for column in columns})
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError as exc:
        raise ValidationError(f"相互作用输出位于目标目录之外：{path}") from exc


def _output_records(root: Path, paths: Sequence[Path]) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for path, raw in zip(paths, output_fingerprints(paths)):
        record = dict(raw)
        record["path"] = _relative(path, root)
        records.append(record)
    return records


def _canonical_fingerprint(record: Mapping[str, object]) -> dict[str, object]:
    if record.get("missing"):
        return {"path": str(record.get("path", "")), "missing": True}
    return {
        "path": str(record.get("path", "")),
        "size": int(record.get("size", 0)),
        "sha256": str(record.get("sha256", "")),
        "strategy": str(record.get("strategy", "")),
    }


def _input_fingerprints(request: ResidueInteractionRequest) -> dict[str, dict[str, object]]:
    raw = output_fingerprints((request.topology, request.trajectory))
    return {"topology": dict(raw[0]), "trajectory": dict(raw[1])}


def _stable_hash(payload: Mapping[str, object]) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_residue_interaction_signature(
    request: ResidueInteractionRequest,
    *,
    input_fingerprints: Mapping[str, Mapping[str, object]] | None = None,
) -> tuple[str, dict[str, object]]:
    """Return a scientific signature and canonical evidence payload."""

    pairs = build_selected_pairs(request.catalog, request.selected_keys)
    entries = tuple(
        dict.fromkeys(
            entry.key
            for pair in pairs
            for entry in (pair.first, pair.second)
        )
    )
    by_key = {entry.key: entry for entry in request.catalog.entries}
    fingerprints = (
        {name: dict(record) for name, record in input_fingerprints.items()}
        if input_fingerprints is not None
        else _input_fingerprints(request)
    )
    payload: dict[str, object] = {
        "analysis_revision": INTERACTION_ANALYSIS_REVISION,
        "inputs": {
            name: _canonical_fingerprint(record)
            for name, record in sorted(fingerprints.items())
        },
        "selected_residues": [
            {
                "key": key,
                "residue_index": int(by_key[key].residue_index),
                "atom_indices": [int(value) for value in by_key[key].atom_indices],
                "heavy_atom_indices": [
                    int(value) for value in by_key[key].heavy_atom_indices
                ],
            }
            for key in entries
        ],
        "thresholds": {
            "contact_cutoff_nm": float(request.contact_cutoff_nm),
            "hbond_distance_cutoff_nm": float(
                request.hbond_distance_cutoff_nm
            ),
            "hbond_angle_cutoff_deg": float(request.hbond_angle_cutoff_deg),
        },
        "chemistry_definition": {
            "state_aware_residue_typing": True,
            "topology_bonded_hydrogen_evidence": True,
            "explicit_ambiguous_status": "ambiguous",
            "metal_coordination_is_not_hydrogen_bond": True,
        },
        "every_stored_frame": True,
    }
    return _stable_hash(payload), payload


def _selected_keys(result: ResidueInteractionResult) -> tuple[str, ...]:
    raw = result.metadata.get("selected_keys", ())
    keys = tuple(str(value) for value in raw)
    if not keys:
        keys = tuple(
            dict.fromkeys(
                str(row.get(column, ""))
                for row in result.timeseries_rows
                for column in ("first_key", "second_key")
                if str(row.get(column, ""))
            )
        )
    if len(keys) < 2 or len(keys) != len(set(keys)):
        raise ValidationError("相互作用结果缺少至少两个唯一的所选稳定键。")
    return keys


def _validate_unit_pair(row: Mapping[str, object], nm_key: str, a_key: str) -> None:
    try:
        nm = float(row[nm_key])
        angstrom = float(row[a_key])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValidationError(f"相互作用输出缺少单位字段：{nm_key}/{a_key}。") from exc
    if not math.isfinite(nm) or nm < 0.0 or not math.isfinite(angstrom):
        raise ValidationError(f"相互作用输出包含无效距离：{nm_key}。")
    if not math.isclose(angstrom, nm * 10.0, rel_tol=1e-12, abs_tol=1e-12):
        raise ValidationError(f"相互作用输出的 nm/Angstrom 单位关系无效：{nm_key}。")


def _validate_result_for_output(result: ResidueInteractionResult) -> None:
    selected = set(_selected_keys(result))
    pair_keys: set[str] = set()
    seen: set[tuple[int, str]] = set()
    for row in result.timeseries_rows:
        pair_key = str(row.get("pair_key", ""))
        first = str(row.get("first_key", ""))
        second = str(row.get("second_key", ""))
        if not pair_key or first not in selected or second not in selected or first == second:
            raise ValidationError("相互作用时间序列包含未选择的残基或无效配对。")
        identity = (int(row.get("frame_index", -1)), pair_key)
        if identity[0] < 0 or identity in seen:
            raise ValidationError("相互作用时间序列包含无效或重复帧/配对。")
        seen.add(identity)
        pair_keys.add(pair_key)
        for nm_key, a_key in _DISTANCE_RELATIONSHIPS:
            _validate_unit_pair(row, nm_key, a_key)
        status = str(row.get("hydrogen_bond_status", ""))
        count = row.get("hydrogen_bond_count")
        if status in {"unavailable", "ambiguous"} and count is not None:
            raise ValidationError(
                f"{status} 氢键数量必须为空，不能写成零。"
            )
        if status not in {"available", "unavailable", "ambiguous"}:
            raise ValidationError("相互作用时间序列包含无效氢键状态。")

    summaries: set[str] = set()
    for row in result.summary_rows:
        pair_key = str(row.get("pair_key", ""))
        if pair_key not in pair_keys or pair_key in summaries:
            raise ValidationError("相互作用汇总包含未知或重复配对。")
        summaries.add(pair_key)
        if str(row.get("first_key", "")) not in selected or str(
            row.get("second_key", "")
        ) not in selected:
            raise ValidationError("相互作用汇总包含未选择的残基。")
        for nm_key, a_key in _SUMMARY_DISTANCE_RELATIONSHIPS:
            _validate_unit_pair(row, nm_key, a_key)
        status = str(row.get("hydrogen_bond_status", ""))
        occupancy = float(row.get("hydrogen_bond_occupancy", math.nan))
        if status in {"unavailable", "ambiguous"}:
            if not math.isnan(occupancy):
                raise ValidationError(f"{status} 氢键占有率必须是 NaN。")
        elif status != "available" or not math.isfinite(occupancy):
            raise ValidationError("相互作用汇总包含无效氢键占有率。")
    if summaries != pair_keys or not pair_keys:
        raise ValidationError("相互作用汇总未覆盖全部配对。")

    for row in result.hydrogen_bond_rows:
        if (
            str(row.get("pair_key", "")) not in pair_keys
            or str(row.get("donor_residue_key", "")) not in selected
            or str(row.get("acceptor_residue_key", "")) not in selected
        ):
            raise ValidationError("氢键明细包含未选择的残基或未知配对。")
        _validate_unit_pair(row, "distance_nm", "distance_angstrom")


def _dedupe_warnings(values: Sequence[object]) -> list[str]:
    return list(dict.fromkeys(str(value) for value in values if str(value).strip()))


def _render_report(
    result: ResidueInteractionResult,
    output_dir: Path,
    *,
    status: str,
    paths: Sequence[Path],
    warnings: Sequence[str],
    failed_plot_paths: Sequence[str],
) -> str:
    metadata = result.metadata
    lines = [
        "# 所选氨基酸相互作用分析报告",
        "",
        f"- 状态：`{status}`",
        f"- 所选稳定键：{', '.join(_selected_keys(result))}",
        f"- 配对数：{int(metadata.get('pair_count', len(result.summary_rows)))}",
        f"- 存储帧数：{int(metadata.get('frame_count', 0))}",
        "- 帧范围：全部存储帧（与 VMD 显示步长无关）",
        f"- 接触阈值：≤ {float(metadata.get('contact_cutoff_nm', 0.45)):g} nm",
        "- 氢键判定：供体-受体距离 ≤ "
        f"{float(metadata.get('hbond_distance_cutoff_nm', 0.35)):g} nm，"
        f"供体-氢-受体角度 ≥ {float(metadata.get('hbond_angle_cutoff_deg', 150.0)):g}°",
        "- 单位关系：所有 Å 数值均由同一 nm 数据按 Å = nm × 10 得到。",
        "",
        "## 配对汇总",
        "",
        "| 配对 | 平均最小距离 (nm) | 接触占有率 | 氢键状态 | 氢键占有率 |",
        "|---|---:|---:|---|---:|",
    ]
    for row in sorted(result.summary_rows, key=lambda item: str(item["pair_key"])):
        hbond_status = str(row["hydrogen_bond_status"])
        occupancy = float(row["hydrogen_bond_occupancy"])
        occupancy_text = f"{occupancy:.6g}" if math.isfinite(occupancy) else "unavailable"
        lines.append(
            f"| `{row['pair_key']}` | {float(row['mean_minimum_distance_nm']):.6g} "
            f"| {float(row['contact_occupancy']):.6g} | {hbond_status} | {occupancy_text} |"
        )
    lines.extend(["", "## 输出文件", ""])
    lines.extend(f"- `{_relative(path, output_dir)}`" for path in paths if path.is_file())
    lines.extend(["", "## 警告", ""])
    lines.extend(f"- {warning}" for warning in warnings)
    if not warnings:
        lines.append("- 无")
    chemistry = metadata.get("chemistry", ())
    if chemistry:
        lines.extend(["", "## 化学状态证据", ""])
        for record in chemistry:
            if not isinstance(record, Mapping):
                continue
            state = record.get("state", "unknown")
            source = record.get("state_source", "unknown")
            ambiguity = record.get("ambiguity_reason")
            suffix = f"；ambiguous={ambiguity}" if ambiguity else ""
            lines.append(
                f"- `{record.get('residue_key', '')}` ({record.get('resname', '')}): "
                f"state=`{state}`, source=`{source}`{suffix}"
            )
    heme_evidence = metadata.get("heme_chemistry_evidence", ())
    if heme_evidence:
        lines.extend(["", "## P450/heme 配位证据", ""])
        lines.append(
            "- 检测到 Fe–S 拓扑配位；该证据属于金属配位，不计入氢键数量。"
        )
    if failed_plot_paths:
        lines.extend(["", "## 未生成的图", ""])
        lines.extend(f"- `{path}`" for path in failed_plot_paths)
    lines.extend(
        [
            "",
            "## 解释边界",
            "",
            "这些距离、接触和氢键指标是描述性结果；不能单独证明结合、功能或稳定性。",
            "氢键状态为 unavailable 时表示拓扑无法用显式键合氢进行判定，绝不等同于零占有率。",
            "氢键状态为 ambiguous 时表示残基质子化/配位证据互相冲突或不足，相关结果不作确定性解释。",
            "",
        ]
    )
    return "\n".join(lines)


def _result_input_fingerprints(
    result: ResidueInteractionResult,
) -> dict[str, dict[str, object]]:
    paths: list[Path] = []
    names: list[str] = []
    for name in ("topology", "trajectory"):
        raw = str(result.metadata.get(name, "")).strip()
        if raw:
            names.append(name)
            paths.append(Path(raw))
    return {
        name: dict(record)
        for name, record in zip(names, output_fingerprints(paths))
    }


def _result_signature(
    result: ResidueInteractionResult,
    inputs: Mapping[str, Mapping[str, object]],
) -> tuple[str, dict[str, object]]:
    metadata = result.metadata
    selected_residues = metadata.get("selected_residues", ())
    payload: dict[str, object] = {
        "analysis_revision": INTERACTION_ANALYSIS_REVISION,
        "inputs": {
            name: _canonical_fingerprint(record)
            for name, record in sorted(inputs.items())
        },
        "selected_residues": list(selected_residues)
        if isinstance(selected_residues, Sequence)
        else [],
        "selected_keys": list(_selected_keys(result)),
        "thresholds": {
            "contact_cutoff_nm": float(metadata.get("contact_cutoff_nm", 0.45)),
            "hbond_distance_cutoff_nm": float(
                metadata.get("hbond_distance_cutoff_nm", 0.35)
            ),
            "hbond_angle_cutoff_deg": float(
                metadata.get("hbond_angle_cutoff_deg", 150.0)
            ),
        },
        "chemistry_definition": {
            "state_aware_residue_typing": True,
            "topology_bonded_hydrogen_evidence": True,
            "explicit_ambiguous_status": "ambiguous",
            "metal_coordination_is_not_hydrogen_bond": True,
        },
        "every_stored_frame": bool(metadata.get("every_stored_frame", True)),
    }
    return _stable_hash(payload), payload


def write_residue_interaction_outputs(
    result: ResidueInteractionResult,
    output_dir: Path,
    *,
    signature: str | None = None,
    signature_payload: Mapping[str, object] | None = None,
    input_fingerprints: Mapping[str, Mapping[str, object]] | None = None,
) -> dict[str, object]:
    """Atomically write three canonical CSV files, report, and initial manifest."""

    _validate_result_for_output(result)
    output_dir = Path(output_dir)
    data_dir = output_dir / "data"
    timeseries_csv = data_dir / "selected_pair_timeseries.csv"
    summary_csv = data_dir / "selected_pair_summary.csv"
    hydrogen_bonds_csv = data_dir / "selected_pair_hydrogen_bonds.csv"
    report = output_dir / REPORT_NAME
    manifest_path = output_dir / MANIFEST_NAME
    _write_csv_atomic(timeseries_csv, PAIR_TIMESERIES_COLUMNS, result.timeseries_rows)
    _write_csv_atomic(summary_csv, PAIR_SUMMARY_COLUMNS, result.summary_rows)
    _write_csv_atomic(
        hydrogen_bonds_csv, HYDROGEN_BOND_COLUMNS, result.hydrogen_bond_rows
    )
    inputs = {
        str(name): dict(record)
        for name, record in (
            input_fingerprints or _result_input_fingerprints(result)
        ).items()
    }
    if signature is None or signature_payload is None:
        derived_signature, derived_payload = _result_signature(result, inputs)
        signature = signature or derived_signature
        signature_payload = signature_payload or derived_payload
    warnings = _dedupe_warnings(result.warnings)
    numeric_paths = [timeseries_csv, summary_csv, hydrogen_bonds_csv]
    _atomic_text(
        report,
        _render_report(
            result,
            output_dir,
            status=PENDING_PLOT_STATUS,
            paths=numeric_paths,
            warnings=warnings,
            failed_plot_paths=(),
        ),
    )
    initial_outputs = [*numeric_paths, report]
    metadata = result.metadata
    selected_residues = metadata.get("selected_residues", ())
    manifest: dict[str, object] = {
        "schema_version": INTERACTION_OUTPUT_SCHEMA_VERSION,
        "analysis_revision": INTERACTION_ANALYSIS_REVISION,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": PENDING_PLOT_STATUS,
        "signature": str(signature),
        "signature_payload": dict(signature_payload),
        "inputs": inputs,
        "selected_keys": list(_selected_keys(result)),
        "selected_residues": list(selected_residues)
        if isinstance(selected_residues, Sequence)
        else [],
        "thresholds": {
            "contact_cutoff_nm": float(metadata.get("contact_cutoff_nm", 0.45)),
            "hbond_distance_cutoff_nm": float(
                metadata.get("hbond_distance_cutoff_nm", 0.35)
            ),
            "hbond_angle_cutoff_deg": float(
                metadata.get("hbond_angle_cutoff_deg", 150.0)
            ),
        },
        "methods": {
            "canonical_distance_unit": "nm",
            "angstrom_conversion": "angstrom = nm * 10",
            "every_stored_frame": bool(metadata.get("every_stored_frame", True)),
            "pair_scope": "explicitly_selected_stable_keys_only",
            "pbc_geometry": "minimum_image_on_processed_full_trajectory",
        },
        "frame_count": int(metadata.get("frame_count", 0)),
        "pair_count": int(metadata.get("pair_count", len(result.summary_rows))),
        "hydrogen_bond_status": str(metadata.get("hydrogen_bond_status", "")),
        "hydrogen_bond_statuses": dict(metadata.get("hydrogen_bond_statuses", {})),
        "chemistry": list(metadata.get("chemistry", ())),
        "chemistry_ambiguities": list(metadata.get("chemistry_ambiguities", ())),
        "heme_chemistry_evidence": list(
            metadata.get("heme_chemistry_evidence", ())
        ),
        "warnings": warnings,
        "failed_plot_paths": [],
        "outputs": [_relative(path, output_dir) for path in initial_outputs],
        "output_fingerprints": _output_records(output_dir, initial_outputs),
    }
    _atomic_json(manifest_path, manifest)
    return {
        "status": PENDING_PLOT_STATUS,
        "signature": str(signature),
        "manifest": str(manifest_path.resolve()),
        "report": str(report.resolve()),
        "timeseries_csv": str(timeseries_csv.resolve()),
        "summary_csv": str(summary_csv.resolve()),
        "hydrogen_bonds_csv": str(hydrogen_bonds_csv.resolve()),
        "plot_paths": [],
        "failed_plot_paths": [],
        "outputs": list(manifest["outputs"]),
        "warnings": warnings,
        "pair_count": int(manifest["pair_count"]),
        "frame_count": int(manifest["frame_count"]),
        "cache_reused": False,
    }


def _matplotlib():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _publication_style()
    return plt


def _attempt_save(
    fig,
    output_base: Path,
    *,
    cancelled: CancelledCallback | None,
    warnings: list[str],
    failed_paths: list[str],
) -> list[Path]:
    _check_cancelled(cancelled)
    intended = tuple(output_base.with_suffix(suffix) for suffix in _FORMATS)
    try:
        return [Path(path) for path in _save_figure(fig, output_base)]
    except WorkflowCancelled:
        raise
    except Exception as exc:  # noqa: BLE001 - individual render failures are nonfatal
        for path in intended:
            path.unlink(missing_ok=True)
            failed_paths.append(str(path))
        warnings.append(f"图表 {output_base.name} 生成失败：{exc}")
        return []


def _distance_plot(
    rows: Sequence[Mapping[str, object]],
    nm_column: str,
    title: str,
    variant: str,
    output_base: Path,
    *,
    cancelled: CancelledCallback | None,
    warnings: list[str],
    failed_paths: list[str],
) -> list[Path]:
    plt = _matplotlib()
    fig, axis = plt.subplots(figsize=(5.4, 3.35), constrained_layout=True)
    try:
        points = []
        for row in rows:
            try:
                time_ns = float(row["time_ns"])
                value_nm = float(row[nm_column])
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(time_ns) and math.isfinite(value_nm):
                points.append((time_ns, value_nm))
        if not points:
            return []
        x = np.asarray([point[0] for point in points], dtype=float)
        y_nm = np.asarray([point[1] for point in points], dtype=float)
        scale = 10.0 if variant == "angstrom" else 1.0
        axis.plot(x, y_nm * scale, color="#0F4D92", linewidth=1.15)
        axis.set_xlabel("Time (ns)")
        axis.set_ylabel(f"{title} ({'Å' if variant == 'angstrom' else 'nm'})")
        if variant == "dual_unit":
            secondary = axis.secondary_yaxis(
                "right",
                functions=(lambda nm: nm * 10.0, lambda angstrom: angstrom / 10.0),
            )
            secondary.set_ylabel(f"{title} (Å)")
        axis.set_title(title)
        return _attempt_save(
            fig,
            output_base,
            cancelled=cancelled,
            warnings=warnings,
            failed_paths=failed_paths,
        )
    finally:
        plt.close(fig)


def _state_plot(
    rows: Sequence[Mapping[str, object]],
    output_base: Path,
    *,
    cancelled: CancelledCallback | None,
    warnings: list[str],
    failed_paths: list[str],
) -> list[Path]:
    plt = _matplotlib()
    fig, axis = plt.subplots(figsize=(5.4, 3.35), constrained_layout=True)
    try:
        times = np.asarray([float(row["time_ns"]) for row in rows], dtype=float)
        contact = np.asarray([1.0 if bool(row["contact"]) else 0.0 for row in rows])
        axis.step(times, contact, where="post", label="Contact", color="#0F4D92")
        statuses = {str(row.get("hydrogen_bond_status", "")) for row in rows}
        if statuses == {"available"}:
            hbond = np.asarray(
                [1.0 if int(row.get("hydrogen_bond_count", 0)) > 0 else 0.0 for row in rows]
            )
            axis.step(
                times,
                hbond,
                where="post",
                label="Hydrogen bond",
                color="#9A4D8E",
                linestyle="--",
            )
        else:
            axis.text(
                0.5,
                0.85,
                "Hydrogen bond unavailable",
                transform=axis.transAxes,
                ha="center",
            )
        axis.set_xlabel("Time (ns)")
        axis.set_ylabel("State (0/1)")
        axis.set_yticks((0, 1))
        axis.set_ylim(-0.1, 1.1)
        axis.set_title("Contact and hydrogen-bond state")
        axis.legend(loc="best")
        return _attempt_save(
            fig,
            output_base,
            cancelled=cancelled,
            warnings=warnings,
            failed_paths=failed_paths,
        )
    finally:
        plt.close(fig)


def _heatmap(
    result: ResidueInteractionResult,
    value_column: str,
    title: str,
    output_base: Path,
    *,
    unavailable_mask: bool,
    cancelled: CancelledCallback | None,
    warnings: list[str],
    failed_paths: list[str],
) -> list[Path]:
    keys = _selected_keys(result)
    index = {key: number for number, key in enumerate(keys)}
    matrix = np.full((len(keys), len(keys)), np.nan, dtype=float)
    unavailable: set[tuple[int, int]] = set()
    for row in result.summary_rows:
        first = index[str(row["first_key"])]
        second = index[str(row["second_key"])]
        if unavailable_mask and str(row["hydrogen_bond_status"]) in {
            "unavailable",
            "ambiguous",
        }:
            unavailable.update(((first, second), (second, first)))
            continue
        value = float(row[value_column])
        matrix[first, second] = matrix[second, first] = value
    plt = _matplotlib()
    fig, axis = plt.subplots(
        figsize=(max(4.2, len(keys) * 0.25), max(3.8, len(keys) * 0.25)),
        constrained_layout=True,
    )
    try:
        image = axis.imshow(
            np.ma.masked_invalid(matrix), cmap="viridis", vmin=0.0, vmax=1.0
        )
        axis.set_xticks(range(len(keys)), labels=keys, rotation=90)
        axis.set_yticks(range(len(keys)), labels=keys)
        axis.set_title(title)
        fig.colorbar(image, ax=axis, label="Occupancy")
        # Self-pairs are outside the analysis contract.  Keep the diagonal
        # masked and label it as not applicable instead of implying 100%
        # self-contact or self hydrogen bonding.
        for diagonal_index in range(len(keys)):
            axis.text(
                diagonal_index,
                diagonal_index,
                "—",
                ha="center",
                va="center",
                fontsize=6,
                color="black",
            )
        if unavailable:
            for row_index, column_index in unavailable:
                axis.text(
                    column_index,
                    row_index,
                    "N/A",
                    ha="center",
                    va="center",
                    fontsize=5,
                    color="black",
                )
        return _attempt_save(
            fig,
            output_base,
            cancelled=cancelled,
            warnings=warnings,
            failed_paths=failed_paths,
        )
    finally:
        plt.close(fig)


def _mean_distance_plot(
    result: ResidueInteractionResult,
    variant: str,
    output_base: Path,
    *,
    cancelled: CancelledCallback | None,
    warnings: list[str],
    failed_paths: list[str],
) -> list[Path]:
    rows = sorted(result.summary_rows, key=lambda row: str(row["pair_key"]))
    labels = [str(row["pair_key"]) for row in rows]
    values_nm = np.asarray(
        [float(row["mean_minimum_distance_nm"]) for row in rows], dtype=float
    )
    plt = _matplotlib()
    fig, axis = plt.subplots(
        figsize=(max(5.4, len(rows) * 0.22), 3.6), constrained_layout=True
    )
    try:
        scale = 10.0 if variant == "angstrom" else 1.0
        axis.bar(np.arange(len(rows)), values_nm * scale, color="#42949E")
        axis.set_xticks(np.arange(len(rows)), labels=labels, rotation=90)
        axis.set_ylabel(
            f"Mean minimum heavy-atom distance ({'Å' if variant == 'angstrom' else 'nm'})"
        )
        if variant == "dual_unit":
            secondary = axis.secondary_yaxis(
                "right",
                functions=(lambda nm: nm * 10.0, lambda angstrom: angstrom / 10.0),
            )
            secondary.set_ylabel("Mean minimum heavy-atom distance (Å)")
        axis.set_title("Selected-pair mean minimum distances")
        return _attempt_save(
            fig,
            output_base,
            cancelled=cancelled,
            warnings=warnings,
            failed_paths=failed_paths,
        )
    finally:
        plt.close(fig)


def plot_residue_interactions(
    result: ResidueInteractionResult,
    output_dir: Path,
    *,
    progress: ProgressCallback | None = None,
    cancelled: CancelledCallback | None = None,
    warnings: list[str] | None = None,
    failed_plot_paths: list[str] | None = None,
) -> list[Path]:
    """Write heatmaps, unit figures, and deterministic top-20 pair plots."""

    _validate_result_for_output(result)
    output_dir = Path(output_dir)
    warning_sink = warnings if warnings is not None else []
    failed_sink = failed_plot_paths if failed_plot_paths is not None else []
    plots_dir = output_dir / "plots"
    outputs: list[Path] = []
    tasks_total = 5 + min(len(result.summary_rows), MAX_INDIVIDUAL_PAIR_PLOTS) * 7
    completed = 0

    def record(paths: Sequence[Path]) -> None:
        nonlocal completed
        outputs.extend(paths)
        completed += 1
        if progress is not None:
            progress("正在生成所选氨基酸相互作用图", completed, tasks_total)

    record(
        _heatmap(
            result,
            "contact_occupancy",
            "Contact occupancy of selected residues",
            plots_dir / "contact_occupancy_heatmap",
            unavailable_mask=False,
            cancelled=cancelled,
            warnings=warning_sink,
            failed_paths=failed_sink,
        )
    )
    record(
        _heatmap(
            result,
            "hydrogen_bond_occupancy",
            "Hydrogen-bond occupancy of selected residues",
            plots_dir / "hydrogen_bond_occupancy_heatmap",
            unavailable_mask=True,
            cancelled=cancelled,
            warnings=warning_sink,
            failed_paths=failed_sink,
        )
    )
    for variant in ("nm", "angstrom", "dual_unit"):
        record(
            _mean_distance_plot(
                result,
                variant,
                plots_dir / f"pair_mean_distance_{variant}",
                cancelled=cancelled,
                warnings=warning_sink,
                failed_paths=failed_sink,
            )
        )

    def rank_key(row: Mapping[str, object]) -> tuple[float, str]:
        try:
            value = float(row["std_minimum_distance_nm"])
        except (KeyError, TypeError, ValueError):
            value = float("nan")
        return (-value if math.isfinite(value) else math.inf, str(row["pair_key"]))

    ranked = [
        row
        for row in sorted(result.summary_rows, key=rank_key)
        if math.isfinite(float(row["std_minimum_distance_nm"]))
    ][:MAX_INDIVIDUAL_PAIR_PLOTS]
    for summary_row in ranked:
        pair_key = str(summary_row["pair_key"])
        pair_rows = [
            row for row in result.timeseries_rows if str(row["pair_key"]) == pair_key
        ]
        pair_dir = plots_dir / "top_pairs" / safe_pair_name(pair_key)
        for column, stem, title in (
            ("com_distance_nm", "com_distance", "Center-of-mass distance"),
            (
                "minimum_distance_nm",
                "minimum_distance",
                "Minimum heavy-atom distance",
            ),
        ):
            for variant in ("nm", "angstrom", "dual_unit"):
                record(
                    _distance_plot(
                        pair_rows,
                        column,
                        title,
                        variant,
                        pair_dir / f"{stem}_{variant}",
                        cancelled=cancelled,
                        warnings=warning_sink,
                        failed_paths=failed_sink,
                    )
                )
        record(
            _state_plot(
                pair_rows,
                pair_dir / "contact_and_hbond_state",
                cancelled=cancelled,
                warnings=warning_sink,
                failed_paths=failed_sink,
            )
        )
    return outputs


def _load_manifest(path: Path) -> dict[str, object] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def finalize_residue_interaction_outputs(
    result: ResidueInteractionResult,
    output_dir: Path,
    summary: Mapping[str, object],
    *,
    plot_paths: Sequence[Path] = (),
    warnings: Sequence[str] = (),
    failed_plot_paths: Sequence[str] = (),
) -> dict[str, object]:
    """Finalize report/fingerprints after plotting, retaining numeric results."""

    output_dir = Path(output_dir)
    manifest_path = Path(str(summary["manifest"]))
    manifest = _load_manifest(manifest_path)
    if manifest is None:
        raise ValidationError("所选残基相互作用清单在完成前损坏。")
    merged_warnings = _dedupe_warnings((*result.warnings, *warnings))
    failed = list(dict.fromkeys(str(value) for value in failed_plot_paths))
    relative_failed: list[str] = []
    for value in failed:
        path = Path(value)
        try:
            relative_failed.append(_relative(path, output_dir))
        except ValidationError:
            relative_failed.append(str(value))
    status = PARTIAL_PLOT_STATUS if relative_failed else COMPLETE_STATUS
    numeric_paths = [
        Path(str(summary["timeseries_csv"])),
        Path(str(summary["summary_csv"])),
        Path(str(summary["hydrogen_bonds_csv"])),
    ]
    successful_plots = sorted(
        {Path(path).resolve() for path in plot_paths if Path(path).is_file()},
        key=lambda path: _relative(path, output_dir),
    )
    report = Path(str(summary["report"]))
    report_paths = [*numeric_paths, *successful_plots]
    _atomic_text(
        report,
        _render_report(
            result,
            output_dir,
            status=status,
            paths=report_paths,
            warnings=merged_warnings,
            failed_plot_paths=relative_failed,
        ),
    )
    outputs = sorted(
        {path.resolve() for path in (*numeric_paths, report, *successful_plots)},
        key=lambda path: _relative(path, output_dir),
    )
    manifest.update(
        {
            "status": status,
            "warnings": merged_warnings,
            "failed_plot_paths": relative_failed,
            "plot_count": len(successful_plots),
            "outputs": [_relative(path, output_dir) for path in outputs],
            "output_fingerprints": _output_records(output_dir, outputs),
        }
    )
    _atomic_json(manifest_path, manifest)
    finalized = dict(summary)
    finalized.update(
        {
            "status": status,
            "plot_paths": [str(path) for path in successful_plots],
            "failed_plot_paths": relative_failed,
            "outputs": list(manifest["outputs"]),
            "warnings": merged_warnings,
            "cache_reused": False,
        }
    )
    return finalized


def _same_fingerprint(old: Mapping[str, object], new: Mapping[str, object]) -> bool:
    return all(
        old.get(key) == new.get(key)
        for key in ("path", "size", "sha256", "strategy", "missing")
    )


def _safe_manifest_paths(
    output_dir: Path, raw_outputs: object
) -> tuple[list[str], list[Path]] | None:
    if not isinstance(raw_outputs, list) or not raw_outputs:
        return None
    relatives: list[str] = []
    paths: list[Path] = []
    for raw in raw_outputs:
        if not isinstance(raw, str) or not raw.strip():
            return None
        candidate = (output_dir / raw).resolve()
        try:
            candidate.relative_to(output_dir)
        except ValueError:
            return None
        relatives.append(raw)
        paths.append(candidate)
    return relatives, paths


def _read_csv(path: Path) -> list[dict[str, str]] | None:
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))
    except (OSError, UnicodeError, csv.Error):
        return None


def _finite_csv_unit(row: Mapping[str, str], nm_key: str, a_key: str) -> bool:
    try:
        nm = float(row[nm_key])
        angstrom = float(row[a_key])
    except (KeyError, TypeError, ValueError):
        return False
    return (
        math.isfinite(nm)
        and nm >= 0.0
        and math.isfinite(angstrom)
        and math.isclose(angstrom, nm * 10.0, rel_tol=1e-12, abs_tol=1e-12)
    )


def _validate_cached_csvs(
    output_dir: Path, manifest: Mapping[str, object]
) -> dict[str, Path] | None:
    keys_raw = manifest.get("selected_keys")
    if not isinstance(keys_raw, list):
        return None
    keys = tuple(str(value) for value in keys_raw)
    if len(keys) < 2 or len(keys) > 50 or len(keys) != len(set(keys)):
        return None
    frame_count = manifest.get("frame_count")
    pair_count = manifest.get("pair_count")
    if not isinstance(frame_count, int) or frame_count <= 0:
        return None
    expected_pair_count = len(keys) * (len(keys) - 1) // 2
    if not isinstance(pair_count, int) or pair_count != expected_pair_count:
        return None
    data = output_dir / "data"
    paths = {
        "timeseries_csv": data / "selected_pair_timeseries.csv",
        "summary_csv": data / "selected_pair_summary.csv",
        "hydrogen_bonds_csv": data / "selected_pair_hydrogen_bonds.csv",
    }
    timeseries = _read_csv(paths["timeseries_csv"])
    summaries = _read_csv(paths["summary_csv"])
    hbond_rows = _read_csv(paths["hydrogen_bonds_csv"])
    if timeseries is None or summaries is None or hbond_rows is None:
        return None
    if len(timeseries) != frame_count * pair_count or len(summaries) != pair_count:
        return None
    allowed = set(keys)
    seen: set[tuple[int, str]] = set()
    pair_definitions: dict[str, tuple[str, str]] = {}
    for row in timeseries:
        first, second = row.get("first_key", ""), row.get("second_key", "")
        pair_key = row.get("pair_key", "")
        if first not in allowed or second not in allowed or first == second or not pair_key:
            return None
        try:
            frame_index = int(row.get("frame_index", ""))
        except ValueError:
            return None
        identity = (frame_index, pair_key)
        if frame_index < 0 or frame_index >= frame_count or identity in seen:
            return None
        seen.add(identity)
        previous = pair_definitions.setdefault(pair_key, (first, second))
        if previous != (first, second):
            return None
        if not all(_finite_csv_unit(row, *columns) for columns in _DISTANCE_RELATIONSHIPS):
            return None
        status = row.get("hydrogen_bond_status", "")
        count = row.get("hydrogen_bond_count", "").strip()
        if status in {"unavailable", "ambiguous"} and count not in {"", "NaN", "nan"}:
            return None
        if status not in {"available", "unavailable", "ambiguous"}:
            return None
    if len(seen) != frame_count * pair_count or len(pair_definitions) != pair_count:
        return None
    expected_pairs = {frozenset(pair) for pair in combinations(keys, 2)}
    observed_pairs = {frozenset(pair) for pair in pair_definitions.values()}
    if observed_pairs != expected_pairs:
        return None
    counts_by_pair: dict[str, set[int]] = {
        pair_key: set() for pair_key in pair_definitions
    }
    for frame_index, pair_key in seen:
        counts_by_pair[pair_key].add(frame_index)
    expected_frames = set(range(frame_count))
    if any(frame_indices != expected_frames for frame_indices in counts_by_pair.values()):
        return None
    summary_keys: set[str] = set()
    for row in summaries:
        pair_key = row.get("pair_key", "")
        if pair_key not in pair_definitions or pair_key in summary_keys:
            return None
        summary_keys.add(pair_key)
        if (
            row.get("first_key", ""),
            row.get("second_key", ""),
        ) != pair_definitions[pair_key]:
            return None
        if not all(
            _finite_csv_unit(row, *columns)
            for columns in _SUMMARY_DISTANCE_RELATIONSHIPS
        ):
            return None
        status = row.get("hydrogen_bond_status", "")
        occupancy = row.get("hydrogen_bond_occupancy", "").strip()
        if status in {"unavailable", "ambiguous"} and occupancy not in {"", "NaN", "nan"}:
            return None
        if status not in {"available", "unavailable", "ambiguous"}:
            return None
    for row in hbond_rows:
        pair_key = row.get("pair_key", "")
        if (
            pair_key not in pair_definitions
            or row.get("donor_residue_key", "") not in allowed
            or row.get("acceptor_residue_key", "") not in allowed
            or {
                row.get("donor_residue_key", ""),
                row.get("acceptor_residue_key", ""),
            }
            != set(pair_definitions[pair_key])
            or not _finite_csv_unit(row, "distance_nm", "distance_angstrom")
        ):
            return None
    return paths


def load_valid_residue_interaction_cache(
    output_dir: Path, signature: str
) -> dict[str, object] | None:
    """Return a complete cache only after fingerprints and CSV invariants pass."""

    output_dir = Path(output_dir).resolve()
    manifest_path = output_dir / MANIFEST_NAME
    manifest = _load_manifest(manifest_path)
    if manifest is None:
        return None
    if (
        manifest.get("schema_version") != INTERACTION_OUTPUT_SCHEMA_VERSION
        or manifest.get("analysis_revision") != INTERACTION_ANALYSIS_REVISION
        or manifest.get("status") != COMPLETE_STATUS
        or str(manifest.get("signature", "")) != str(signature)
    ):
        return None
    resolved = _safe_manifest_paths(output_dir, manifest.get("outputs"))
    recorded = manifest.get("output_fingerprints")
    if resolved is None or not isinstance(recorded, list):
        return None
    raw_outputs, paths = resolved
    if len(paths) != len(recorded):
        return None
    current = _output_records(output_dir, paths)
    if any(
        not isinstance(old, Mapping)
        or not _same_fingerprint(old, new)
        or new.get("missing")
        or int(new.get("size", 0)) <= 0
        for old, new in zip(recorded, current)
    ):
        return None
    csv_paths = _validate_cached_csvs(output_dir, manifest)
    if csv_paths is None:
        return None
    by_name = {Path(raw).name: path for raw, path in zip(raw_outputs, paths)}
    return {
        "status": COMPLETE_STATUS,
        "signature": str(signature),
        "manifest": str(manifest_path),
        "report": str(by_name.get(REPORT_NAME, output_dir / REPORT_NAME)),
        "timeseries_csv": str(csv_paths["timeseries_csv"]),
        "summary_csv": str(csv_paths["summary_csv"]),
        "hydrogen_bonds_csv": str(csv_paths["hydrogen_bonds_csv"]),
        "plot_paths": [
            str(path)
            for path in paths
            if "plots" in path.relative_to(output_dir).parts
        ],
        "failed_plot_paths": [],
        "outputs": list(raw_outputs),
        "warnings": list(manifest.get("warnings", ())),
        "pair_count": int(manifest["pair_count"]),
        "frame_count": int(manifest["frame_count"]),
        "cache_reused": True,
        "_manifest_payload": manifest,
    }


def _replace_with_permission_retry(source: Path, destination: Path) -> None:
    """Replace one path after bounded retries for transient Windows locks."""

    for attempt in range(len(_PROMOTION_RETRY_DELAYS) + 1):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt >= len(_PROMOTION_RETRY_DELAYS):
                raise
            time.sleep(_PROMOTION_RETRY_DELAYS[attempt])


def _promote_directory(staging: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    backup = destination.parent / f".{destination.name}.backup-{uuid4().hex}"
    had_destination = destination.exists()
    try:
        if had_destination:
            _replace_with_permission_retry(destination, backup)
        _replace_with_permission_retry(staging, destination)
    except Exception:
        if destination.exists() and not had_destination:
            shutil.rmtree(destination, ignore_errors=True)
        if backup.exists() and not destination.exists():
            _replace_with_permission_retry(backup, destination)
        raise
    else:
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)


def _relocate_summary(
    summary: Mapping[str, object], old_root: Path, new_root: Path
) -> dict[str, object]:
    relocated = dict(summary)
    for key in (
        "manifest",
        "report",
        "timeseries_csv",
        "summary_csv",
        "hydrogen_bonds_csv",
    ):
        value = relocated.get(key)
        if not value:
            continue
        path = Path(str(value))
        try:
            relative = path.resolve().relative_to(old_root.resolve())
        except ValueError:
            continue
        relocated[key] = str((new_root / relative).resolve())
    relocated["plot_paths"] = [
        str((new_root / Path(path).resolve().relative_to(old_root.resolve())).resolve())
        for path in relocated.get("plot_paths", ())
    ]
    return relocated


def run_selected_residue_interactions(
    request: ResidueInteractionRequest,
    output_dir: Path,
    *,
    progress: ProgressCallback | None = None,
    cancelled: CancelledCallback | None = None,
) -> dict[str, object]:
    """Analyze, plot, fingerprint, cache, and atomically publish interactions."""

    output_dir = Path(output_dir).resolve()
    inputs = _input_fingerprints(request)
    signature, signature_payload = build_residue_interaction_signature(
        request, input_fingerprints=inputs
    )
    cached = load_valid_residue_interaction_cache(output_dir, signature)
    if cached is not None:
        return cached
    _check_cancelled(cancelled)
    staging = Path(
        tempfile.mkdtemp(prefix=".si-", dir=str(output_dir.parent))
    )
    try:
        result = analyze_selected_residue_interactions(
            request, progress=progress, cancelled=cancelled
        )
        summary = write_residue_interaction_outputs(
            result,
            staging,
            signature=signature,
            signature_payload=signature_payload,
            input_fingerprints=inputs,
        )
        plot_warnings: list[str] = []
        failed_paths: list[str] = []
        plot_paths = plot_residue_interactions(
            result,
            staging,
            progress=progress,
            cancelled=cancelled,
            warnings=plot_warnings,
            failed_plot_paths=failed_paths,
        )
        _check_cancelled(cancelled)
        summary = finalize_residue_interaction_outputs(
            result,
            staging,
            summary,
            plot_paths=plot_paths,
            warnings=plot_warnings,
            failed_plot_paths=failed_paths,
        )
        _promote_directory(staging, output_dir)
        return _relocate_summary(summary, staging, output_dir)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


__all__ = [
    "COMPLETE_STATUS",
    "HYDROGEN_BOND_COLUMNS",
    "INTERACTION_OUTPUT_SCHEMA_VERSION",
    "MANIFEST_NAME",
    "PAIR_SUMMARY_COLUMNS",
    "PAIR_TIMESERIES_COLUMNS",
    "PARTIAL_PLOT_STATUS",
    "REPORT_NAME",
    "build_residue_interaction_signature",
    "finalize_residue_interaction_outputs",
    "load_valid_residue_interaction_cache",
    "plot_residue_interactions",
    "run_selected_residue_interactions",
    "safe_pair_name",
    "write_residue_interaction_outputs",
]
