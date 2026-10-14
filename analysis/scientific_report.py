"""Evidence-based figure interpretation and MD/HTML/PDF analysis reports.

This module deliberately interprets only values that were actually written by
GROMACS.  It does not call a language model and never invents significance,
mechanisms or missing observables.  Each figure receives the same six-part
record required by the AutoGMX UI: caption, key values, analysis, scientific
meaning, related evidence and limitations.
"""

from __future__ import annotations

import csv
import html
import io
import json
import math
import os
import re
import statistics
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

from .big_thesis_reporting import collect_big_thesis_report
from .plotting import _publication_style, pca_projection_data, read_xvg, xvg_time_axis_label
from .artifact_manifest import atomic_write_bytes, atomic_write_json, _replace_with_retry
from .runtime_metadata import normalize_runtime_metadata
from .legacy_result_adapter import load_snapshot_or_legacy
from .metadata_references import (
    MetadataReferenceError, is_metadata_reference, metadata_reference,
    resolve_metadata_references,
)
from .provenance import digest_json
from .report_evidence import normalize_frozen_report_evidence
from .result_model import AnalysisStatus, thaw_json
from .result_registry import FrozenAnalysisResultRegistry
from .report_consistency import RenderedResult, ReportRenderTrace
from .frozen_report_projection import project_frozen_figure


LEGACY_REPORT_WARNING = (
    "Legacy project: result provenance is unverified. Numeric scientific interpretation "
    "is suppressed until the analysis is rerun."
)


def _snapshot_report_rows(snapshot, records, output_root):
    """Align presentation rows while retaining one canonical trace per result."""
    root = Path(os.path.abspath(str(output_root)))

    def normalized(source):
        if not source:
            return None
        path = Path(str(source))
        full = Path(os.path.abspath(str(path if path.is_absolute() else root / path)))
        try:
            return full.relative_to(root).as_posix()
        except ValueError:
            return None

    by_source = {}
    result_sources = {}
    for result in snapshot.results:
        source_stats = result.statistics.get('by_source', {})
        sources = set(source_stats) if isinstance(source_stats, Mapping) else set()
        metadata_sources = result.details.get('figure_analyses_by_source', {})
        if isinstance(metadata_sources, Mapping):
            sources.update(metadata_sources)
        declared_sources = result.details.get('result_keys_by_source', {})
        if isinstance(declared_sources, Mapping):
            sources.update(source for source, key in declared_sources.items() if key == result.key)
        if result.details.get('legacy_source'):
            sources.add(result.details['legacy_source'])
        result_sources[result.key] = tuple(sorted(sources))
        for source in sources:
            source_key = normalized(source)
            if source_key is not None:
                by_source.setdefault(source_key, set()).add(result.key)

    paired = {result.key: [] for result in snapshot.results}
    for record in records:
        source = str(record.get('source') or '')
        source_key = normalized(source)
        if source and source_key is None:
            continue
        matches = [(known, next(iter(keys))) for known, keys in by_source.items()
                   if len(keys) == 1 and source_key == known]
        known_source, mapped_key = matches[0] if len(matches) == 1 else (None, None)
        claimed_key = record.get('result_key')
        if mapped_key and claimed_key and mapped_key != claimed_key:
            continue
        key = mapped_key or claimed_key
        if snapshot.get(key) is None:
            continue
        if result_sources[key] and mapped_key != key:
            continue
        paired[key].append((record, known_source if result_sources[key] else None))
    analyses, figures, rendered = [], [], []
    for result in snapshot.results:
        key = result.key
        usable = result.allows_scientific_interpretation
        diagnostic = result.status is AnalysisStatus.SUSPECT
        stats = thaw_json(result.statistics) if usable or diagnostic else {}
        associations = list(paired[key])
        represented = {normalized(source) for _, source in associations}
        associations.extend((None, source) for source in result_sources[key]
                            if normalized(source) not in represented)
        associations = associations or [(None, None)]
        for record, source in associations:
            analysis = project_frozen_figure(result, source=source)
            label = '诊断值（不用于科学结论）' if diagnostic else '冻结结果统计'
            evidence = f'{label}: {json.dumps(stats, ensure_ascii=False)}' if stats else ''
            analysis.update({
                'result_key': key, 'status': result.status.value,
                'rendered_statistics': stats, 'evidence_text': evidence,
                'sampling': result.sampling.to_dict() if result.sampling else None,
                'artifact_ids': list(result.artifacts),
            })
            if analysis.get('validation_diagnostic'):
                analysis['validation_reference'] = (
                    f'report_manifest.json#/figure_analyses/{len(analyses)}/scientific_validation'
                )
            analyses.append(analysis)
            figures.append(record or {})
        rendered.append(RenderedResult(key, result.status, stats, result.sampling,
                                       result.warnings, result.artifacts, usable))
    return figures, analyses, rendered


FIGURE_TITLES = {
    "temperature": "温度随时间变化",
    "pressure": "压力随时间变化",
    "density": "密度随时间变化",
    "potential_energy": "势能随时间变化",
    "total_energy": "总能量随时间变化",
    "kinetic_energy": "动能随时间变化",
    "conserved_energy": "守恒能量随时间变化",
    "volume": "体系体积随时间变化",
    "protein_rmsd": "蛋白结构 RMSD",
    "ligand_rmsd": "配体重原子 RMSD（蛋白拟合后）",
    "rmsf": "残基柔性 RMSF",
    "gyration": "蛋白回转半径 Rg",
    "sasa": "溶剂可及表面积 SASA",
    "hbond": "受体–配体氢键",
    "distance": "受体–配体质心距离（COM）",
    "contacts": "受体–配体最小距离 / 接触数",
    "secondary_structure": "二级结构组成",
    "pca": "PCA 构象空间",
    "pca_eigenvalues": "PCA 特征值（方差）谱",
    "clustering": "构象聚类",
    "dccm": "动态交叉相关矩阵 DCCM",
    "residue_matrix": "残基距离/接触矩阵",
    "free_energy_landscape": "基于轨迹概率的相对自由能景观",
    "trajectory_animation": "完整轨迹构象动画预览",
    "generic": "分子动力学分析结果",
}

FIGURE_TITLES_EN = {
    "temperature": "Temperature versus time",
    "pressure": "Pressure versus time",
    "density": "Density versus time",
    "potential_energy": "Potential energy versus time",
    "total_energy": "Total energy versus time",
    "kinetic_energy": "Kinetic energy versus time",
    "conserved_energy": "Conserved energy versus time",
    "volume": "Simulation box volume versus time",
    "protein_rmsd": "Protein structural RMSD",
    "ligand_rmsd": "Ligand heavy-atom RMSD after protein fitting",
    "rmsf": "Per-residue structural flexibility (RMSF)",
    "gyration": "Radius of gyration of the selected object",
    "sasa": "Solvent-accessible surface area",
    "hbond": "Receptor-ligand hydrogen bonds",
    "distance": "Receptor-ligand center-of-mass distance (COM)",
    "contacts": "Receptor-ligand minimum distance / contact count",
    "secondary_structure": "Secondary-structure composition",
    "pca": "PCA conformational space",
    "pca_eigenvalues": "PCA eigenvalue (variance) spectrum",
    "clustering": "Conformational clustering",
    "dccm": "Dynamic cross-correlation matrix",
    "residue_matrix": "Residue distance/contact matrix",
    "free_energy_landscape": "Trajectory-probability relative free-energy landscape",
    "trajectory_animation": "Whole-trajectory conformational overview",
    "generic": "Molecular-dynamics analysis result",
}

METRIC_QUESTIONS = {
    "protein_rmsd": "所选受体/复合物原子相对参考构象的整体偏移是否形成相对平台？",
    "ligand_rmsd": "在受体拟合后，该配体相对参考姿势的重原子偏移如何随时间变化？",
    "rmsf": "在当前拟合和采样区间内，哪些受体残基或配体原子波动较大？",
    "gyration": "所选对象的整体紧凑程度是否随时间出现持续变化？",
    "hbond": "对象 A 与对象 B 之间按 GROMACS 几何定义识别的氢键数量或几何分布如何？",
    "distance": "对象 A 与对象 B 的质心距离如何随时间变化？",
    "contacts": "重原子对象 A 与对象 B 的最小距离或记录的可配置 cutoff 内接触数如何变化？",
    "sasa": "所选对象对溶剂可及的表面积如何随时间变化？",
    "pca": "所选原子在前两个主成分方向上覆盖了哪些构象区域？",
    "pca_eigenvalues": "各主成分解释的坐标方差如何随特征向量序号衰减？",
    "free_energy_landscape": "当前轨迹在 PC1–PC2 空间中哪些已采样区域概率较高、相对自由能较低？",
    "dccm": "同一受体中不同 Cα 位移在当前轨迹内呈现怎样的相关或反相关模式？",
    "residue_matrix": "同一受体中残基 i 与残基 j 的平均最小距离如何分布？",
    "temperature": "所选时间区间内的温度均值、波动和漂移情况如何？",
    "pressure": "所选时间区间内的压力长期均值和趋势如何？",
    "density": "所选时间区间内的体系密度是否形成相对平台？",
    "potential_energy": "所选时间区间内的势能是否仍有持续漂移？",
    "total_energy": "所选时间区间内的总能量趋势是否存在异常漂移？",
    "kinetic_energy": "所选时间区间内的动能均值和波动如何？",
    "conserved_energy": "所选时间区间内记录的守恒量是否出现持续漂移？",
    "volume": "所选时间区间内模拟盒体积是否形成相对平台？",
    "clustering": "所选对象在指定聚类方法和截断值下形成了哪些构象簇？",
    "trajectory_animation": "完整分析区间内是否存在值得进一步定量复核的大尺度构象变化？",
    "generic": "该数据在当前分析选择和时间区间内呈现怎样的数值变化？",
}


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _json_safe_report_value(value: Any) -> Any:
    """Apply the shared finite runtime rule to descriptive report metadata."""
    return normalize_runtime_metadata(value)


def _frozen_summary_evidence(snapshot):
    """Return one association-checked, conflict-checked frozen projection."""
    reasons = []
    records = []
    component_reasons = {name: [] for name in ("pca_diagnostics", "trajectory_capability", "frame_sources")}

    def unavailable(component, result_key, reason):
        reason = str(reason or f"{component}_unavailable")
        component_reasons[component].append({"result_key": result_key, "reason": reason})
        reasons.append(f"{result_key}:{component}:{reason}")

    for result in snapshot.results:
        try:
            details = resolve_metadata_references(thaw_json(result.details))
        except MetadataReferenceError:
            reasons.append(f"{result.key}:metadata_reference_invalid")
            for component in component_reasons:
                unavailable(component, result.key, "metadata_reference_invalid")
            continue
        value = details.get("report_evidence") if isinstance(details, Mapping) else None
        if not isinstance(value, Mapping):
            reasons.append(f"{result.key}:report_evidence_missing")
            for component in component_reasons:
                unavailable(component, result.key, "report_evidence_missing")
            continue
        record = normalize_frozen_report_evidence(value)
        if record.get("available") is not True:
            reasons.append(f"{result.key}:{record.get('reason') or 'unavailable'}")
            for component in component_reasons:
                unavailable(component, result.key, record.get("reason"))
            continue
        if (record.get("result_key") != result.key
                or record.get("run_id") != snapshot.run_id
                or record.get("execution_id") != snapshot.execution_id
                or record.get("result_status") != result.status.value):
            reasons.append(f"{result.key}:result_association_mismatch")
            for component in component_reasons:
                unavailable(component, result.key, "result_association_mismatch")
            continue
        records.append((result, record))
        for component in ("pca_diagnostics", "trajectory_capability"):
            if record.get(component) is None:
                unavailable(component, result.key, record.get(f"{component}_reason"))

    pca_candidates = [
        (record["pca_diagnostics"], result.key, result.status.value)
        for result, record in records
        if isinstance(record.get("pca_diagnostics"), Mapping)
    ]
    pca_diagnostics = None
    pca_result_keys = []
    pca_statuses = []
    if pca_candidates:
        pca_digests = {digest_json(item[0]) for item in pca_candidates}
        if len(pca_digests) == 1:
            pca_diagnostics = pca_candidates[0][0]
            pca_result_keys = [item[1] for item in pca_candidates]
            pca_statuses = sorted({item[2] for item in pca_candidates})
        else:
            reasons.append("pca_diagnostics_conflict")
            for _, result_key, _ in pca_candidates:
                unavailable("pca_diagnostics", result_key, "pca_diagnostics_conflict")

    pca_diagnostic_only = any(status not in {"SUCCESS", "WARNING"} for status in pca_statuses)
    pca_usage = ("diagnostic_only: investigation only; no normal scientific conclusion"
                 if pca_diagnostic_only else "frozen result-local diagnostics")
    pca_associations = [{"result_key": key, "status": status, "usage": pca_usage}
                        for _, key, status in pca_candidates if pca_diagnostics is not None]

    capability_candidates = [record["trajectory_capability"] for _, record in records
                             if isinstance(record.get("trajectory_capability"), Mapping)]
    trajectory_capability = None
    if capability_candidates:
        capability_digests = {digest_json(item) for item in capability_candidates}
        if len(capability_digests) == 1:
            trajectory_capability = capability_candidates[0]
        else:
            reasons.append("trajectory_capability_conflict")
            for result, record in records:
                if record.get("trajectory_capability") is not None:
                    unavailable("trajectory_capability", result.key, "trajectory_capability_conflict")

    sources = []
    by_source = {}
    conflicts = set()
    for result, record in records:
        for row in record.get("frame_sources", []):
            if not isinstance(row, Mapping) or row.get("result_key") != result.key:
                unavailable("frame_sources", result.key, "result_association_mismatch")
                continue
            # Several outcomes may read the same materialized trajectory. Its
            # measurement must agree even when object/result associations differ.
            key = (row.get("trajectory_role"),
                   os.path.normcase(os.path.normpath(row["trajectory_path"])))
            row_digest = digest_json({field: row.get(field) for field in (
                "trajectory_sha256", "actual_frame_count", "actual_reader_status", "sampling_policy",
            )})
            if key in by_source and by_source[key] != row_digest:
                conflicts.add(key)
            else:
                by_source[key] = row_digest
            sources.append((key, dict(row)))
    if conflicts:
        reasons.append("frame_source_conflict")
        for key, row in sources:
            if key in conflicts:
                unavailable("frame_sources", row["result_key"], "frame_source_conflict")
    sources = [row for key, row in sources if key not in conflicts]
    projection = {
        "schema_version": 1,
        "run_id": snapshot.run_id,
        "execution_id": snapshot.execution_id,
        "result_set_digest": snapshot.result_set_digest,
        "available": bool(pca_diagnostics or trajectory_capability or sources),
        "reason": "; ".join(dict.fromkeys(reasons)),
        "pca_diagnostics": pca_diagnostics,
        "pca_result_keys": pca_result_keys,
        "pca_result_statuses": pca_statuses,
        "pca_associations": pca_associations,
        "pca_usage": pca_usage if pca_diagnostics is not None else "unknown/not recorded",
        "component_reasons": component_reasons,
        "trajectory_capability": trajectory_capability,
        "frame_sources": sources,
        "result_keys": [result.key for result, _ in records],
    }
    return normalize_runtime_metadata(projection)


def _summary_component_reason(projection, component):
    entries = (projection.get("component_reasons") or {}).get(component) or ()
    return "; ".join(f"{item['result_key']}:{item['reason']}" for item in entries)


def _text_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, Sequence):
        return [str(item) for item in value if str(item).strip()]
    return [str(value)]


def _component_object(
    name: str,
    component_id: str,
    role: str,
    selection: str,
    *,
    id_source: str = "analysis_index_group",
    selection_identity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "name": str(name or "未记录"),
        "component_id": str(component_id or "未记录"),
        "role": str(role or "未记录"),
        "selection": str(selection or "未记录"),
        "id_source": id_source,
    }
    if selection_identity is not None:
        value["selection_identity"] = dict(selection_identity)
    return value


def _normalize_component_object(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, str):
        return _component_object(value, value, "未记录", value, id_source="legacy")
    if not isinstance(value, Mapping):
        return None
    name = value.get("name") or value.get("label") or value.get("display_name")
    component_id = (
        value.get("component_id") or value.get("id") or value.get("group")
        or value.get("selection")
    )
    selection = value.get("selection") or value.get("group") or component_id
    if not any((name, component_id, selection)):
        return None
    identity = value.get("selection_identity")
    if isinstance(identity, Mapping):
        identity = {
            str(key): item for key, item in identity.items()
            if key not in {"index_path", "index_sha256"}
        }
    return _component_object(
        str(name or component_id or selection),
        str(component_id or "未记录"),
        str(value.get("role") or "未记录"),
        str(selection or "未记录"),
        id_source=str(value.get("id_source") or "legacy"),
        selection_identity=identity if isinstance(identity, Mapping) else None,
    )


def _ligand_group_from_source(source: Path | None) -> str | None:
    """Recover the exact per-ligand index group from standard output names."""
    if source is None:
        return None
    stem = source.stem.casefold()
    match = re.search(
        r"(?:^|_)ligand_(.+?)(?:_after_protein_fit|_atoms|_count|"
        r"_distance_distribution|_angle_distribution|_com|"
        r"_minimum_distance|_contact_count)?$",
        stem,
    )
    if not match:
        if stem == "ligand":
            return "Ligand"
        return None
    token = match.group(1).strip("_")
    return f"Ligand_{token.upper()}" if token else "Ligand"


def _display_ligand_name(group: str) -> str:
    return group.removeprefix("Ligand_") if group.startswith("Ligand_") else group


def _resolved_reference_mode(
    context: Mapping[str, Any], provenance: Mapping[str, Any],
) -> str:
    """Derive the RMSD reference policy from recorded evidence only.

    An explicit configuration/provenance mode wins. Otherwise the recorded
    reference description is inspected. Results whose reference cannot be
    established stay ``legacy_unknown``; the report never guesses "TPR".
    """
    mode = str(context.get("rmsd_reference_mode") or "").strip().lower()
    if mode in {"tpr", "first_analyzed_frame"}:
        return mode
    reference = provenance.get("reference")
    if isinstance(reference, Mapping):
        parts = [str(value) for value in reference.values() if value]
    elif isinstance(reference, str):
        parts = [reference]
    else:
        parts = []
    parameters = provenance.get("parameters")
    if isinstance(parameters, Mapping):
        parts.append(str(parameters.get("reference_mode") or ""))
    text = " ".join(parts).casefold()
    if "first_analyzed_frame" in text or "effective trajectory frame" in text:
        return "first_analyzed_frame"
    if "tpr" in text:
        return "tpr"
    return "legacy_unknown"


def _reference_label(context: Mapping[str, Any], noun: str) -> str:
    """Name the RMSD reference using the resolved policy, not a fixed label."""
    mode = str(context.get("rmsd_reference_mode") or "legacy_unknown").strip().lower()
    if mode == "first_analyzed_frame":
        return f"分析区间第一帧参考{noun}"
    if mode == "tpr":
        return f"TPR 参考{noun}"
    return f"旧版未记录参考{noun}"


def _default_objects(
    kind: str,
    source: Path | None,
    context: Mapping[str, Any],
) -> tuple[dict[str, str], dict[str, str] | None]:
    stem = source.stem.casefold() if source is not None else ""
    receptor_group = str(context.get("receptor_group") or "Receptor")
    receptor_ids = _text_list(context.get("receptor_component_ids"))
    receptor_id = ", ".join(receptor_ids) if receptor_ids else receptor_group
    receptor_name = str(
        context.get("receptor_name")
        or ("蛋白受体" if receptor_group == "Protein" else
            "核酸受体" if receptor_group == "Nucleic" else "受体")
    )
    receptor = _component_object(
        receptor_name,
        receptor_id,
        "受体",
        receptor_group,
        id_source="configured_component" if receptor_ids else "analysis_index_group",
    )
    ligand_groups = _text_list(context.get("ligand_groups"))
    ligand_group = _ligand_group_from_source(source)
    if ligand_group is None and len(ligand_groups) == 1:
        ligand_group = ligand_groups[0]
    ligand_component_ids = _mapping(context.get("ligand_component_ids"))
    ligand_names = _mapping(context.get("ligand_names"))

    def ligand_object(group: str) -> dict[str, str]:
        component_id = str(ligand_component_ids.get(group) or group)
        return _component_object(
            str(ligand_names.get(group) or _display_ligand_name(group)),
            component_id,
            "配体",
            group,
            id_source=(
                "configured_component"
                if group in ligand_component_ids else "analysis_index_group"
            ),
        )

    aggregate_ligands = (
        _component_object(
            "全部单独选择的配体",
            ", ".join(str(ligand_component_ids.get(group) or group) for group in ligand_groups)
            or "Ligand（旧元数据未记录成员）",
            "配体比较集合",
            ", ".join(ligand_groups) or "Ligand",
            id_source="configured_component" if ligand_component_ids else "analysis_index_group",
        )
        if "ligands" in stem
        else None
    )
    ligand = aggregate_ligands or (ligand_object(ligand_group) if ligand_group else None)

    if kind in {"temperature", "pressure", "density", "potential_energy",
                "total_energy", "kinetic_energy", "conserved_energy", "volume"}:
        return _component_object(
            "完整模拟体系", "System", "热力学体系", "System"
        ), None
    if kind == "ligand_rmsd":
        measured_ligand = ligand or _component_object(
            "配体", "未记录", "配体", "Ligand", id_source="legacy_missing"
        )
        reference_ligand = dict(measured_ligand)
        reference_ligand["name"] = (
            f"{measured_ligand['name']}的{_reference_label(context, '姿势')}"
        )
        reference_ligand["role"] = "参考构象"
        return measured_ligand, reference_ligand
    if kind == "rmsf" and ligand is not None:
        return ligand, None
    if kind == "gyration" and stem == "complex":
        return _component_object(
            "受体 + 主配体（legacy Complex）",
            "受体 + 主配体",
            "legacy primary-ligand complex",
            "Complex",
        ), None
    if kind == "sasa":
        if stem == "complex":
            return _component_object(
                "受体 + 选中配体 + 配置辅因子", "Molecular_Complex",
                "分子复合物", "Molecular_Complex",
            ), None
        if ligand is not None:
            return ligand, None
        return receptor, None
    if kind in {"hbond", "distance", "contacts"}:
        return receptor, ligand or _component_object(
            "配体", "未记录", "配体", "Ligand", id_source="legacy_missing"
        )
    if kind == "dccm":
        return (
            _component_object(
                f"{receptor_name}的 Cα 残基 i", receptor_id, "受体残基 i",
                "C-alpha", id_source=receptor["id_source"],
            ),
            _component_object(
                f"{receptor_name}的 Cα 残基 j", receptor_id, "受体残基 j",
                "C-alpha", id_source=receptor["id_source"],
            ),
        )
    if kind == "residue_matrix":
        return (
            _component_object(
                f"{receptor_name}的残基 i", receptor_id, "受体残基 i",
                receptor_group, id_source=receptor["id_source"],
            ),
            _component_object(
                f"{receptor_name}的残基 j", receptor_id, "受体残基 j",
                receptor_group, id_source=receptor["id_source"],
            ),
        )
    if kind in {"pca", "pca_eigenvalues", "free_energy_landscape", "clustering"}:
        receptor["selection"] = "Backbone"
        receptor["role"] = "受体构象分析对象"
        return receptor, None
    if kind == "protein_rmsd" and stem == "complex":
        complex_object = _component_object(
            "受体 + 主配体（legacy Complex）", "Complex",
            "legacy primary-ligand complex", "Complex"
        )
        reference_complex = dict(complex_object)
        reference_complex["name"] = (
            f"受体–配体复合物的{_reference_label(context, '构象')}"
        )
        reference_complex["role"] = "参考构象"
        return complex_object, reference_complex
    if kind == "protein_rmsd" and "calpha" in stem:
        receptor["selection"] = "C-alpha"
    elif kind in {"protein_rmsd", "rmsf"} and (
        "backbone" in stem or kind == "protein_rmsd"
    ):
        receptor["selection"] = "Backbone" if "backbone" in stem else receptor_group
    if kind == "protein_rmsd":
        reference_receptor = dict(receptor)
        reference_receptor["name"] = (
            f"{receptor['name']}的{_reference_label(context, '构象')}"
        )
        reference_receptor["role"] = "参考构象"
        return receptor, reference_receptor
    return receptor, None


def _default_selections(
    kind: str,
    source: Path | None,
    object_a: Mapping[str, Any],
    object_b: Mapping[str, Any] | None,
    context: Mapping[str, Any],
) -> dict[str, str]:
    stem = source.stem.casefold() if source is not None else ""
    measured = str(object_a.get("selection") or "未记录")
    fit_selection = str(context.get("trajectory_fit_selection") or "未记录")
    details: dict[str, str] = {
        "measured": measured,
        "trajectory_preprocess_fit": fit_selection,
    }
    if kind in {"protein_rmsd", "ligand_rmsd"}:
        if kind == "ligand_rmsd":
            details.update({"fit": "Backbone", "measured": measured})
        elif stem == "complex":
            details.update({"fit": "Backbone", "measured": "Complex"})
        elif "calpha" in stem and "backbone_aligned" in stem:
            # Distinct name on purpose: this is NOT the legacy self-fit metric.
            details.update({"fit": "Backbone", "measured": "C-alpha"})
        elif "calpha" in stem:
            details.update({"fit": "C-alpha", "measured": "C-alpha"})
        else:
            details.update({"fit": "Backbone", "measured": "Backbone"})
    elif kind == "rmsf":
        details["reported_by"] = "residue" if "residue" in stem else "atom/index position"
    elif kind == "sasa":
        details.update({"surface": measured, "output": measured})
    elif kind == "hbond":
        details.update({
            "reference_group": str(object_a.get("selection") or "未记录"),
            "target_group": str((object_b or {}).get("selection") or "未记录"),
            "atoms": "所选组中由 GROMACS 识别的供体/受体及其氢原子",
        })
    elif kind == "distance":
        details.update({
            "object_a": f"COM of {object_a.get('selection', '未记录')}",
            "object_b": f"COM of {(object_b or {}).get('selection', '未记录')}",
        })
    elif kind == "contacts":
        details.update({
            "object_a": str(object_a.get("selection") or "未记录"),
            "object_b": str((object_b or {}).get("selection") or "未记录"),
            "cutoff": "provenance-recorded heavy-atom cutoff" if "contact_count" in stem or "minimum_distance" in stem else "旧元数据未记录",
        })
    elif kind in {"pca", "pca_eigenvalues", "free_energy_landscape"}:
        details.update({"covariance_fit": "Backbone", "projection": "Backbone"})
    elif kind == "dccm":
        details.update({"covariance_fit": "C-alpha", "covariance_analysis": "C-alpha"})
    elif kind == "residue_matrix":
        details["matrix_selection"] = str(object_a.get("selection") or "未记录")
    return details


def _default_method(kind: str, source: Path | None) -> str:
    stem = source.stem.casefold() if source is not None else ""
    if kind in {"protein_rmsd", "ligand_rmsd"}:
        return "gmx rms"
    if kind == "rmsf":
        return "gmx rmsf"
    if kind == "gyration":
        return "gmx gyrate"
    if kind == "sasa":
        return "gmx sasa"
    if kind == "hbond":
        if "distance_distribution" in stem:
            return "gmx hbond 的供体–受体距离分布"
        if "angle_distribution" in stem:
            return "gmx hbond 的氢键角度分布"
        return "gmx hbond 氢键计数"
    if kind == "distance":
        return "gmx distance 的组间质心（COM）距离"
    if kind == "contacts":
        return (
            "gmx mindist 的重原子对接触计数（阈值由 provenance 记录）"
            if "contact_count" in stem
            else "gmx mindist 的组间最小原子距离"
        )
    if kind == "pca":
        return "gmx covar + gmx anaeig（PC1/PC2）"
    if kind == "pca_eigenvalues":
        return "gmx covar 的特征值谱（横轴为特征向量序号，纵轴为该模态方差）"
    if kind == "free_energy_landscape":
        return "PC1/PC2 轨迹概率的 Boltzmann 反演（ΔG = −RT ln P）"
    if kind == "dccm":
        return "Cα 笛卡尔协方差归一化得到的 DCCM"
    if kind == "residue_matrix":
        return "gmx mdmat 的残基平均最小距离矩阵"
    if kind in {"temperature", "pressure", "density", "potential_energy",
                "total_energy", "kinetic_energy", "conserved_energy", "volume"}:
        return "gmx energy"
    return "原始分析文件的直接可视化"


def build_figure_metadata(
    record: Mapping[str, Any],
    report_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a complete, backward-compatible figure-description contract.

    New records may supply ``figure_metadata``.  Older records containing only
    ``source/kind/files`` are conservatively reconstructed from standard
    AutoGMX filenames; unknown identities remain explicitly ``未记录``.
    """
    source_raw = record.get("source")
    source = Path(str(source_raw)) if source_raw else None
    kind = infer_figure_kind(source, record)
    context = {
        **_mapping(report_context),
        **_mapping(record.get("_report_context")),
    }
    supplied = {
        **_mapping(record.get("metadata")),
        **_mapping(record.get("figure_metadata")),
    }
    provenance = _mapping(record.get("provenance"))
    parameters = _mapping(provenance.get("parameters"))
    trajectory_role = str(
        parameters.get("trajectory_role")
        or _mapping(provenance.get("trajectory_policy")).get(
            "metric_trajectory_role"
        )
        or ""
    )
    context.update(_mapping(supplied.get("context")))
    context["rmsd_reference_mode"] = _resolved_reference_mode(context, provenance)
    canonical_evidence: dict[str, Any] = {}

    supplied_objects = supplied.get("objects")
    objects = list(supplied_objects) if isinstance(supplied_objects, Sequence) and not isinstance(supplied_objects, str) else []
    object_a = _normalize_component_object(
        supplied.get("object_a") or record.get("object_a")
        or provenance.get("object_a")
        or (objects[0] if objects else None)
    )
    object_b = _normalize_component_object(
        supplied.get("object_b") or record.get("object_b")
        or provenance.get("object_b")
        or (objects[1] if len(objects) > 1 else None)
    )
    default_a, default_b = _default_objects(kind, source, context)
    object_a = object_a or default_a
    object_b = object_b if object_b is not None else default_b

    def configured_identity(item: dict[str, Any] | None) -> dict[str, Any] | None:
        if item is None:
            return None
        selection = item.get("selection", "")
        identity = item.get("selection_identity")
        if isinstance(identity, Mapping):
            semantic = str(identity.get("semantic_type") or "named_selection")
            configured_ligands = _mapping(context.get("ligand_component_ids"))
            configured_component_groups = _mapping(context.get("component_group_ids"))
            identity_components = _text_list(identity.get("component_ids"))
            resolved_ligands = [
                str(configured_ligands.get(name) or configured_component_groups.get(name) or name)
                for name in identity_components
            ]
            receptor_components = _text_list(context.get("receptor_component_ids"))
            if semantic in {"legacy_complex_primary_ligand", "selected_complex", "molecular_complex"}:
                component_ids = [*receptor_components, *resolved_ligands]
            elif semantic in {"selected_ligand", "selected_ligand_heavy_atoms"}:
                component_ids = resolved_ligands
            elif semantic == "receptor_selection":
                component_ids = receptor_components or identity_components
            else:
                component_ids = resolved_ligands
            item["component_id"] = ", ".join(component_ids) or str(identity.get("group_name") or selection)
            item["selection_semantic_type"] = semantic
            item["selection_atom_count"] = str(identity.get("atom_count") or 0)
            item["selection_membership_sha256"] = str(identity.get("membership_sha256") or "")
            item["id_source"] = "verified_index_membership"
            if semantic == "legacy_complex_primary_ligand":
                item["name"] = "受体 + 主配体（legacy Complex）"
            elif semantic == "legacy_complex_membership_only":
                item["name"] = "Complex（历史索引成员；组成未记录）"
            elif semantic == "selected_complex":
                item["name"] = "受体 + 所有选中配体（Selected_Complex）"
            elif semantic == "molecular_complex":
                item["name"] = "受体 + 选中配体 + 配置辅因子（Molecular_Complex）"
            elif semantic == "selected_ligand_heavy_atoms":
                item["name"] = f"{item.get('name') or selection}（重原子）"
            return item
        ligand_ids = _mapping(context.get("ligand_component_ids"))
        ligand_names = _mapping(context.get("ligand_names"))
        receptor_group = str(context.get("receptor_group") or "")
        receptor_ids = _text_list(context.get("receptor_component_ids"))
        # Heavy-atom companion groups are the same object measured on a
        # restricted atom set; resolve them to the underlying component.
        ligand_key = selection
        if (
            isinstance(selection, str)
            and selection not in ligand_ids
            and selection.endswith("_Heavy")
        ):
            ligand_key = selection[: -len("_Heavy")]
        if ligand_key in ligand_ids:
            item["heavy_atoms_only"] = ligand_key != selection
            item["component_id"] = str(ligand_ids[ligand_key])
            configured_name = str(
                ligand_names.get(ligand_key) or item.get("name") or ligand_key
            )
            item["name"] = (
                f"{configured_name}的{_reference_label(context, '姿势')}"
                if item.get("role") in {"参考构象", "reference-structure"}
                else configured_name
            )
            item["id_source"] = "configured_component"
        elif receptor_ids and selection in {
            receptor_group, "Backbone", "C-alpha", "Complex", "Selected_Complex", "Molecular_Complex",
        }:
            component_ids = list(receptor_ids)
            if selection == "Complex":
                primary_group = str(context.get("primary_ligand_group") or "")
                component_ids.extend(
                    [str(ligand_ids.get(primary_group) or primary_group)]
                    if primary_group else []
                )
            elif selection in {"Selected_Complex", "Molecular_Complex"}:
                component_ids.extend(
                    str(ligand_ids.get(group) or group)
                    for group in _text_list(context.get("ligand_groups"))
                )
            item["component_id"] = ", ".join(component_ids)
            item["id_source"] = "configured_component"
        return item

    object_a = configured_identity(object_a) or default_a
    object_b = configured_identity(object_b)

    selections = _default_selections(kind, source, object_a, object_b, context)
    if trajectory_role == "geometry":
        selections.pop("trajectory_preprocess_fit", None)
    legacy_selection = supplied.get("atom_selection") or record.get("atom_selection")
    if legacy_selection:
        selections["legacy_atom_selection"] = str(legacy_selection)
    selections.update({
        str(key): str(value) for key, value in _mapping(supplied.get("selections")).items()
        if value is not None and str(value)
    })
    selections.update({
        str(key): str(value)
        for key, value in _mapping(provenance.get("selection")).items()
        if value is not None and str(value)
    })
    for key in ("fit_selection", "measure_selection", "surface_selection"):
        value = supplied.get(key) or record.get(key)
        if value is not None:
            selections[key] = str(value)

    time_range = _mapping(supplied.get("time_range"))
    if not time_range:
        time_range = _mapping(provenance.get("time_window_ns"))
    if not time_range:
        time_range = _mapping(context.get("time_range"))
    reference = _mapping(supplied.get("reference"))
    provenance_reference = provenance.get("reference")
    if provenance_reference and "definition" not in reference:
        reference["definition"] = str(provenance_reference)
    provenance_fit = _mapping(provenance.get("fit"))
    if provenance_fit.get("group"):
        reference.setdefault("metric_fit_group", str(provenance_fit["group"]))
    topology = context.get("topology")
    if topology and "structure" not in reference:
        reference["structure"] = str(topology)
    if kind in {
        "protein_rmsd", "ligand_rmsd", "rmsf", "pca",
        "pca_eigenvalues", "dccm",
    }:
        reference.setdefault(
            "definition",
            "GROMACS `-s` 参考结构；具体帧/坐标由所记录 TPR 定义"
            if topology else "旧版元数据未记录具体参考结构",
        )
    preprocess_fit = context.get("trajectory_fit_selection")
    if trajectory_role == "geometry":
        reference.setdefault(
            "trajectory_preprocessing",
            "周期性边界校正后的 GeometryAnalysisTrajectory；此几何测量未执行指标专属拟合",
        )
    elif preprocess_fit:
        reference.setdefault(
            "trajectory_preprocessing",
            f"周期性边界校正后按 {preprocess_fit} 做 rot+trans 拟合",
        )
    elif "trajectory_preprocessing" not in reference:
        reference["trajectory_preprocessing"] = "旧版元数据未记录"

    units = _mapping(supplied.get("units"))
    if provenance.get("unit"):
        units.setdefault("y", str(provenance["unit"]))
    identity = _mapping(object_a.get("selection_identity"))
    if identity:
        selections["semantic_type"] = str(identity.get("semantic_type") or "unresolved")
        selections["selection_atom_count"] = str(identity.get("atom_count") or 0)
        selections["selection_membership_sha256"] = str(identity.get("membership_sha256") or "")
    image_definition = _mapping(parameters.get("ligand_image_definition"))
    if image_definition:
        assessment = _mapping(image_definition.get("temporal_unwrap_assessment"))
        selections["ligand_periodic_image_policy"] = str(image_definition.get("mapping_policy") or "unrecorded")
        selections["ligand_temporal_policy"] = str(image_definition.get("policy") or "unrecorded")
        selections["ligand_temporal_assumption"] = str(image_definition.get("assumption") or "unrecorded")
        selections["ligand_temporal_assessment_status"] = str(assessment.get("status") or "unrecorded")
        selections["ligand_temporal_assessment_policy_version"] = str(assessment.get("policy_version") or "unrecorded")
        selections["ligand_temporal_assessment_confidence"] = str(assessment.get("confidence") or "unrecorded")
        selections["ligand_anchor_validation_code"] = str(image_definition.get("anchor_validation_code") or image_definition.get("upstream_image_code") or "unrecorded")
        selections["ligand_component_image_reference"] = json.dumps(
            image_definition.get("component_image_reference") or {}, sort_keys=True,
        )
        risk_evidence = {
            key: assessment.get(key) for key in (
                "minimum_image_step", "sampling_interval", "lattice_tie_frames",
                "risk_frames", "velocity_evidence_available", "velocity_evidence_used",
                "predictive_evidence_available", "heuristic",
            )
        }
        canonical_evidence["ligand_temporal_risk_evidence"] = risk_evidence
        selections["ligand_temporal_risk_evidence"] = metadata_reference(
            "#/canonical_evidence/ligand_temporal_risk_evidence", risk_evidence,
            scope="local",
        )
        selections["ligand_image_anchor"] = str(image_definition.get("image_anchor") or "unrecorded")
        selections["ligand_pocket_tether"] = str(image_definition.get("pocket_tether"))
        continuity = _mapping(image_definition.get("continuity_validation"))
        selections["periodic_image_jump_frames_corrected"] = json.dumps(
            continuity.get("periodic_image_jump_frames_corrected") or {},
            sort_keys=True, ensure_ascii=False,
        )
        reference["ligand_relative_motion"] = (
            "receptor-relative trajectory reconstructed under the nearest-image temporal-continuity assumption; "
            "no pocket tether is applied"
        )
        if assessment.get("status") == "SUSPECT":
            reference["ligand_temporal_branch_uncertainty"] = (
                "Temporal branch uncertainty: alternative lattice branches are plausible for one or more saved-frame steps."
            )
    sasa_spatial = _mapping(parameters.get("sasa_spatial_definition"))
    observable_type = str(parameters.get("observable_type") or "")
    if observable_type:
        selections["observable_type"] = observable_type
    if observable_type == "isolated_ligand_sasa":
        reference["sasa_context"] = (
            "isolated ligand SASA measured on GeometryAnalysisTrajectory after independent "
            "component-whole and finite-coordinate validation"
        )
    elif observable_type == "isolated_receptor_sasa":
        reference["sasa_context"] = (
            "isolated receptor SASA measured on GeometryAnalysisTrajectory after independent "
            "component-whole and finite-coordinate validation"
        )
    elif observable_type == "complex_context_sasa":
        reference["sasa_context"] = (
            "complex-context SASA assembled under the configured AutoGMX per-frame "
            "nearest-image policy"
        )
    if sasa_spatial:
        policy = _mapping(sasa_spatial.get("assembly_policy"))
        selections["sasa_assembly_policy"] = str(policy.get("policy") or "unresolved")
        selections["sasa_spatial_status"] = str(sasa_spatial.get("status") or "unresolved")
        selections["sasa_surface_atom_count"] = str(sasa_spatial.get("surface_atom_count") or 0)
        reference["sasa_image_policy_id"] = str(
            sasa_spatial.get("image_policy_id") or "unrecorded"
        )
        reference["sasa_periodic_image_policy"] = str(
            sasa_spatial.get("mapping_description")
            or sasa_spatial.get("periodic_image_policy")
            or "unrecorded"
        )
    if parameters.get("cutoff_nm") is not None:
        selections.setdefault("cutoff", f"{parameters['cutoff_nm']} nm")
    # Thermodynamic output has two intentionally different statistical layers:
    # the primary Average/Err.Est./RMSD/Tot-Drift evidence emitted by
    # ``gmx energy`` from the EDR, and descriptive statistics computed from the
    # exported XVG for plotting.  Keep both visible so a figure cannot silently
    # promote Python summaries to EDR precision.
    thermo_source = provenance.get("statistics_source")
    primary_statistics = _mapping(provenance.get("primary_statistics"))
    time_series_statistics = _mapping(provenance.get("time_series_statistics"))
    return {
        "schema_version": 2,
        "metric": kind,
        "object_a": object_a,
        "object_b": object_b,
        "objects": [item for item in (object_a, object_b) if item is not None],
        "selections": selections,
        "reference": reference,
        "time_range": time_range,
        "units": units,
        "method": str(
            supplied.get("method") or provenance.get("metric")
            or _default_method(kind, source)
        ),
        "statistics_source": str(thermo_source) if thermo_source else None,
        "primary_statistics": dict(primary_statistics),
        "time_series_statistics": dict(time_series_statistics),
        # Large scientific evidence is owned here exactly once.  Other
        # metadata surfaces use integrity-checked references to this object.
        "canonical_evidence": canonical_evidence,
        "canonical_evidence_sha256": digest_json(canonical_evidence),
        "atom_basis": parameters.get("atom_basis"),
        "question": str(
            supplied.get("question") or record.get("question")
            or METRIC_QUESTIONS.get(kind, METRIC_QUESTIONS["generic"])
        ),
        "metadata_source": (
            "record+inference" if supplied or provenance else "legacy_filename_inference"
        ),
    }


def _finite(values: Sequence[float]) -> list[float]:
    return [float(value) for value in values if math.isfinite(float(value))]


def _autocorrelation_summary(values: Sequence[float]) -> tuple[float, float]:
    """Estimate integrated autocorrelation time and effective sample count.

    The initial-positive-sequence estimate is intentionally conservative and
    dependency-light.  It is adequate for warning that adjacent MD frames are
    correlated; independent replicas remain the preferred statistical unit.
    """
    import numpy as np

    array = np.asarray(_finite(values), dtype=float)
    count = int(array.size)
    if count < 4 or float(np.std(array)) <= 1e-15:
        return 0.5, float(max(1, count))
    centered = array - float(np.mean(array))
    variance = float(np.dot(centered, centered))
    limit = min(count // 2, 1000)
    positive_sum = 0.0
    for lag in range(1, limit):
        corr = float(np.dot(centered[:-lag], centered[lag:]) / variance)
        if not math.isfinite(corr) or corr <= 0:
            break
        positive_sum += corr
    tau = max(0.5, 0.5 + positive_sum)
    effective = max(1.0, min(float(count), count / (2.0 * tau)))
    return tau, effective


def series_statistics(
    values: Sequence[float], *, temporal_semantics: str = "TIME_SERIES",
) -> dict[str, Any]:
    """Return statistics appropriate for the declared coordinate semantics.

    Time-series values retain the historical autocorrelation-aware confidence
    fields.  Non-temporal coordinates (for example PCA axes, residue indices,
    eigenmode numbers, or cluster identifiers) receive descriptive statistics
    only; adding frame counts, ESS, ACF, or time-series confidence intervals to
    those values would silently give the wrong scientific meaning.
    """
    clean = _finite(values)
    if not clean:
        raise ValueError("No finite values")
    import numpy as np

    array = np.asarray(clean, dtype=float)
    mean = float(np.mean(array))
    std = float(np.std(array, ddof=1)) if array.size > 1 else 0.0
    q1, median, q3 = (float(item) for item in np.percentile(array, [25, 50, 75]))
    semantics = str(temporal_semantics or "TIME_SERIES").upper()
    if semantics == "NON_TEMPORAL":
        return {
            "n_points": float(array.size),
            "mean": mean,
            "median": median,
            "std": std,
            "q1": q1,
            "q3": q3,
            "iqr": q3 - q1,
            "min": float(np.min(array)),
            "max": float(np.max(array)),
            "temporal_semantics": "NON_TEMPORAL",
        }
    tau, effective = _autocorrelation_summary(array)
    half_width = 1.96 * std / math.sqrt(effective) if effective > 1 else 0.0
    return {
        "n_frames": float(array.size),
        "n_points": float(array.size),
        "mean": mean,
        "median": median,
        "std": std,
        "q1": q1,
        "q3": q3,
        "iqr": q3 - q1,
        "min": float(np.min(array)),
        "max": float(np.max(array)),
        "ci95_low": mean - half_width,
        "ci95_high": mean + half_width,
        "autocorrelation_frames": tau,
        "effective_samples": effective,
        "temporal_semantics": "TIME_SERIES",
    }


def _time_values(x: Sequence[float], xlabel: str) -> tuple[list[float], str]:
    clean = [float(value) for value in x]
    if re.search(r"\bps\b|picosecond", xlabel, re.IGNORECASE):
        return [value / 1000.0 for value in clean], "ns"
    if re.search(r"\bns\b|nanosecond", xlabel, re.IGNORECASE):
        return clean, "ns"
    return clean, xlabel or "x"


def stability_estimate(x: Sequence[float], y: Sequence[float], xlabel: str) -> dict[str, Any]:
    """Estimate a relative plateau from moving-window slope/mean/variance changes."""
    import numpy as np

    length = min(len(x), len(y))
    if length < 12:
        return {"status": "无法判断", "reason": "数据点少于 12 个"}
    times, unit = _time_values(x[:length], xlabel)
    xs = np.asarray(times, dtype=float)
    ys = np.asarray(y[:length], dtype=float)
    finite = np.isfinite(xs) & np.isfinite(ys)
    xs, ys = xs[finite], ys[finite]
    if xs.size < 12 or float(xs[-1] - xs[0]) <= 0:
        return {"status": "无法判断", "reason": "有效时间序列不足"}
    window = max(6, xs.size // 5)
    scale = max(float(np.ptp(ys)), float(np.std(ys)), 1e-12)
    total_span = float(xs[-1] - xs[0])
    slope_limit = 0.08 * scale / total_span
    chosen: int | None = None
    chosen_slope = math.nan
    for start in range(max(1, xs.size // 10), max(2, xs.size - window + 1)):
        tail_x, tail_y = xs[start:], ys[start:]
        if tail_x.size < window:
            break
        slope = float(np.polyfit(tail_x, tail_y, 1)[0])
        middle = start + tail_y.size // 2
        first, second = ys[start:middle], ys[middle:]
        pooled = max(float(np.std(tail_y)), 1e-12)
        mean_shift = abs(float(np.mean(first)) - float(np.mean(second)))
        variance_ratio = (
            max(float(np.var(first)), float(np.var(second)), 1e-12)
            / max(min(float(np.var(first)), float(np.var(second))), 1e-12)
        )
        if abs(slope) <= slope_limit and mean_shift <= 0.6 * pooled and variance_ratio <= 4.0:
            chosen, chosen_slope = start, slope
            break
    overall_slope = float(np.polyfit(xs, ys, 1)[0])
    drift_in_sd = abs(overall_slope * total_span) / max(float(np.std(ys)), 1e-12)
    if chosen is not None:
        status = "已达到相对稳定" if chosen <= xs.size // 2 else "基本稳定但前期调整较长"
        interpretation = (
            "descriptive plateau detected; no strong drift detected in selected interval"
            if chosen <= xs.size // 2 else
            "descriptive plateau detected after a long initial adjustment; "
            "no strong drift detected in selected interval"
        )
        return {
            "status": status,
            "interpretation": interpretation,
            "plateau_start": float(xs[chosen]),
            "time_unit": unit,
            "plateau_mean": float(np.mean(ys[chosen:])),
            "plateau_std": float(np.std(ys[chosen:], ddof=1)) if ys[chosen:].size > 1 else 0.0,
            "tail_slope": chosen_slope,
            "method": "滑动窗口斜率、前后半窗均值变化和方差比联合判定",
        }
    status = "存在持续漂移" if drift_in_sd > 1.0 else "采样可能不足，未解析出明确平台"
    return {
        "status": status,
        "interpretation": (
            "strong drift detected in selected interval; this is not a convergence claim"
            if drift_in_sd > 1.0 else
            "no clear descriptive plateau detected; sampling may be insufficient"
        ),
        "time_unit": unit,
        "overall_slope": overall_slope,
        "method": "滑动窗口斜率、前后半窗均值变化和方差比联合判定",
    }


def infer_figure_kind(source: Path | None, record: Mapping[str, Any]) -> str:
    source_hint = (
        f"{source.parent.name} {source.name}" if source is not None else ""
    )
    text = " ".join([
        source_hint, str(record.get("title", "")), str(record.get("kind", "")),
    ]).lower()
    for key in (
        "temperature", "pressure", "density", "potential_energy", "total_energy",
        "kinetic_energy", "conserved_energy", "volume",
    ):
        if key in text:
            return key
    if "free_energy" in text or "landscape" in text or "basin" in text:
        return "free_energy_landscape"
    if "trajectory_animation" in text or "animation" in text:
        return "trajectory_animation"
    if "eigenval" in text or "eigenvalue" in text:
        return "pca_eigenvalues"
    if "pc1" in text or "pca" in text:
        return "pca"
    if "dccm" in text or "cross-correlation" in text:
        return "dccm"
    if "residue_distance_matrix" in text or "residue_matrix" in text:
        return "residue_matrix"
    if "rmsd" in text:
        return "ligand_rmsd" if "ligand" in text else "protein_rmsd"
    if "rmsf" in text:
        return "rmsf"
    if "gyr" in text:
        return "gyration"
    if "sasa" in text:
        return "sasa"
    if "hbond" in text or "hydrogen" in text:
        return "hbond"
    if "contact" in text or "mindist" in text or "minimum_distance" in text:
        return "contacts"
    if "distance" in text:
        return "distance"
    if "secondary" in text or "dssp" in text:
        return "secondary_structure"
    if "cluster" in text:
        return "clustering"
    return "generic"


def _format(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(number):
        return "不可用"
    return f"{number:.4g}"


def _narrative(kind: str, stats: Mapping[str, Any] | None,
               stability: Mapping[str, Any] | None, *, distribution: bool) -> dict[str, str]:
    mean = _format(stats.get("mean")) if stats else "未提取"
    std = _format(stats.get("std")) if stats else "未提取"
    state = str((stability or {}).get("status", "无法判断"))
    base = (
        f"本图的有效数据均值为 {mean}，标准差为 {std}。"
        f"{'分布图用于显示主要取值区间和多峰特征。' if distribution else ''}"
    )
    analyses = {
        "temperature": (
            base + f" 自动窗口检测结果为“{state}”。需要同时检查平均值与目标温度偏差、"
            "持续漂移和异常尖峰，而不是只观察单一时刻。",
            "温度长期均值与波动是判断恒温耦合是否正常及后续结构分析是否可用的基础。",
            "需结合压力、密度、能量以及 NVT/NPT 质量控制。",
            "短时尖峰不必然表示模拟失败；目标温度未记录时不会臆测偏差。",
        ),
        "pressure": (
            base + f" 长期趋势判定为“{state}”。原子级 MD 的瞬时压力可出现较大正负波动，"
            "应重点判断长期平均与滑动趋势。",
            "长期持续偏移可能提示压力耦合、盒体积或平衡时间需要复核。",
            "需结合体积、密度与 NPT 阶段质量控制。",
            "不得因瞬时压力振幅大而直接判定模拟失败。",
        ),
        "density": (
            base + f" 平台检测结果为“{state}”；前期密度调整应与生产期分开解释。",
            "密度的长期稳定性反映溶剂盒与压力耦合是否完成体积松弛。",
            "需结合水模型、温度、压力与体积；水模型合理密度需按实际条件核对。",
            "未记录水模型或目标密度时不作绝对合格判定。",
        ),
        "potential_energy": (
            base + f" 趋势检测为“{state}”；能量绝对大小受原子数和力场定义影响。",
            "势能松弛和无持续漂移支持体系离开初始高能接触状态。",
            "需结合总能量、温度、结构 RMSD 与 LINCS/数值警告。",
            "不能跨不同原子数体系直接比较势能绝对值。",
        ),
        "total_energy": (
            base + f" 趋势检测为“{state}”。",
            "总能量趋势可辅助识别数值异常或未充分平衡。",
            "需结合动能、势能、守恒能量和积分器/系综设置。",
            "恒温恒压系综下总能量不要求像 NVE 那样严格守恒。",
        ),
        "kinetic_energy": (
            base + f" 趋势检测为“{state}”。",
            "动能与温度共同反映热浴耦合后的速度分布行为。",
            "需结合温度与总能量。",
            "单个动能值不能判断结构稳定性。",
        ),
        "conserved_energy": (
            base + f" 趋势检测为“{state}”。",
            "守恒量的异常漂移可能提示积分或耦合设置需要检查。",
            "需结合系综、时间步长、约束与 LINCS 警告。",
            "不同积分器对“守恒能量”的定义可能不同。",
        ),
        "volume": (
            base + f" 趋势检测为“{state}”。",
            "体积稳定性是判断 NPT 盒尺寸是否完成松弛的重要证据。",
            "需结合压力和密度。",
            "膜体系和各向异性耦合应分别检查盒矢量，单一总体积可能不足。",
        ),
        "protein_rmsd": (
            base + f" 相对平台算法判定为“{state}”。初期上升可代表结构从初始模型向"
            "溶液环境调整；平台开始时间仅是算法估计。",
            "仅在时间诊断支持相对平台时，才可将该区间用于后续柔性和构象描述；这不等同热力学收敛。",
            "需结合 RMSF、Rg、PCA、聚类、分段统计和独立重复。",
            "RMSD 是相对参考构象的整体偏移，不能直接等同活性或热稳定性。",
        ),
        "ligand_rmsd": (
            base + f" 轨迹已先拟合蛋白，平台判定为“{state}”，从而减少整体平移旋转干扰。",
            "较低且稳定的配体 RMSD可支持结合姿势保持；升高可能来自重取向、内部构象变化或解离。",
            "必须联合蛋白–配体距离、接触、氢键和聚类。",
            "不能只凭配体 RMSD 较高就认定配体解离。",
        ),
        "rmsf": (
            base + " 高值表示该残基在当前采样与拟合参考下波动较大。",
            "RMSF 可定位柔性环区或受配体/突变影响的局部区域。",
            "需结合二级结构、活性位点标注、重复轨迹和结构映射。",
            "高 RMSF 不自动等同结构不稳定，末端与 loop 通常更灵活。",
        ),
        "gyration": (
            base + f" 紧凑性趋势判定为“{state}”。",
            "Rg 的长期升高或降低可提示整体膨胀或收缩。",
            "需结合 RMSD、SASA 与二级结构。",
            "较低 Rg 不自动表示体系更稳定。",
        ),
        "sasa": (
            base + f" 暴露面积趋势判定为“{state}”。",
            "SASA 变化可反映整体暴露、配体埋藏或口袋开闭的候选信号。",
            "需结合 Rg、接触、配体距离和口袋体积。",
            "总 SASA 不能区分疏水/亲水贡献，除非相应分量已实际计算。",
        ),
        "hbond": (
            base + " 平均数量只描述总体占有，不代表每一对氢键的稳定性。",
            "持续氢键可能参与配体定位，但需进一步计算供受体对占有率和连续寿命。",
            "需结合距离/角度分布、水桥和接触频率。",
            "当前总体计数不能替代逐氢键占有率分析。",
        ),
        "distance": (
            base + f" 距离趋势判定为“{state}”。",
            "距离可辅助判断配体相对口袋的位置或催化几何预组织。",
            "需结合角度、接触、RMSD和代表构象。",
            "COM 距离不能替代具体反应原子距离，也不能单独证明催化就绪。",
        ),
        "contacts": (
            base + " 接触频率反映当前阈值下的几何邻近。",
            "持续接触残基可能参与配体定位或选择性。",
            "需结合氢键、盐桥、疏水作用与代表结构。",
            "几何接触不是相互作用能，也不直接证明因果机制。",
        ),
        "pca": (
            base + " 散点区域表示在所选原子协方差基底上的构象采样；时间着色可提示状态转移。",
            "PCA 可比较主要构象区域和运动方向。",
            "需结合特征值贡献率、聚类、FEL 和独立重复；多体系比较宜使用共同 PCA 基底。",
            "散点范围较大不自动等同结构不稳定。",
        ),
        "pca_eigenvalues": (
            base + " 横轴是特征向量（主成分）序号，不是时间；纵轴是该模态解释的坐标方差。",
            "特征值衰减可用于判断主要运动是否集中在少数主成分。",
            "需结合累计方差贡献率、PC1/PC2 投影、代表结构和独立重复。",
            "特征值较大只表示该基底中的方差较大，不自动代表功能运动或因果机制。",
        ),
        "free_energy_landscape": (
            base + " 低值盆地对应当前轨迹中概率较高的构象区域。",
            "该图可定位主要几何 FEL 盆地与代表帧；不据此宣称动力学亚稳态。",
            "需结合盆地占有率、聚类、采样收敛和代表结构。",
            "这是由轨迹概率得到的相对构象自由能景观，不是完整反应或结合自由能。",
        ),
        "trajectory_animation": (
            "该动画从轨迹首帧到末帧均匀抽样，使用固定视角与固定坐标范围展示整体构象变化。",
            "它适合快速定位大尺度运动、配体明显位移和需要进一步定量分析的时间区间。",
            "必须联合 RMSD、距离、接触、聚类、PCA 和代表构象进行判断。",
            "动画是定性结构概览；抽帧会遗漏短寿命事件，不能单独证明稳定、结合或自由能变化。",
        ),
        "clustering": (
            base + " 最大簇占比可用于判断主要构象及最后一帧是否具有代表性。",
            "簇中心通常比任意最后一帧更适合作为代表结构。",
            "需报告聚类方法、截断值和簇占比稳定性。",
            "聚类数对算法和阈值敏感。",
        ),
        "dccm": (
            base + " 正值与负值分别表示相关和反相关运动候选区域。",
            "DCCM 可用于提出结构域协同运动或远端动态通信假设。",
            "需结合结构位置、重复轨迹与网络分析。",
            "不得过度解释单个色块；相关运动不证明真实信号传递。",
        ),
        "residue_matrix": (
            base + " 每个像素对应对象 A 的残基 i 与对象 B 的残基 j 在轨迹中的平均最小距离。",
            "低距离区域可用于定位持续几何邻近的残基区段或界面候选。",
            "需结合残基编号映射、接触占有率、代表结构与独立重复。",
            "平均距离会掩盖短时接触；几何邻近不是相互作用能，也不证明因果关系。",
        ),
    }
    analysis, meaning, related, caution = analyses.get(
        kind,
        (base, "该图仅描述当前轨迹中的数值分布或变化。", "需结合其他独立分析。",
         "结论受采样长度、初始结构、力场和重复数量限制。"),
    )
    return {
        "analysis": analysis,
        "meaning": meaning,
        "related": related,
        "caution": caution,
    }


def _axis_unit(label: str) -> str:
    match = re.search(r"[\[(]([^)\]]+)[)\]]", str(label))
    if match and match.group(1).strip():
        return match.group(1).strip()
    if re.search(r"cluster\s*#|eigenvector|index|residue|atom", label, re.IGNORECASE):
        return "无量纲索引"
    return "XVG 未单独标注"


def _is_time_axis(label: str) -> bool:
    return xvg_time_axis_label(label)


def _series_profiles(
    data: Mapping[str, Any], *, temporal_semantics: str | None = None,
) -> list[dict[str, Any]]:
    profiles: list[dict[str, Any]] = []
    columns = list(data.get("columns") or [])
    if len(columns) < 2:
        return profiles
    legends = _mapping(data.get("legends"))
    if temporal_semantics is None:
        diagnostics = _mapping(data.get("diagnostics"))
        temporal_semantics = (
            "NON_TEMPORAL"
            if str(diagnostics.get("x_axis_semantics") or "").upper() == "NON_TEMPORAL"
            else "TIME_SERIES"
        )
    for index, values in enumerate(columns[1:]):
        pairs = [
            (float(x_value), float(y_value))
            for x_value, y_value in zip(columns[0], values)
            if math.isfinite(float(x_value)) and math.isfinite(float(y_value))
        ]
        if not pairs:
            continue
        x_values = [item[0] for item in pairs]
        y_values = [item[1] for item in pairs]
        stats = series_statistics(y_values, temporal_semantics=temporal_semantics)
        midpoint = max(1, len(y_values) // 2)
        first_half = statistics.fmean(y_values[:midpoint])
        second_half = statistics.fmean(y_values[midpoint:]) if midpoint < len(y_values) else first_half
        x_mean = statistics.fmean(x_values)
        denominator = sum((value - x_mean) ** 2 for value in x_values)
        slope = (
            sum(
                (x_value - x_mean) * (y_value - stats["mean"])
                for x_value, y_value in pairs
            ) / denominator
            if denominator > 0 else 0.0
        )
        fitted_change = slope * (max(x_values) - min(x_values))
        scale = max(float(stats["std"]), abs(float(stats["mean"])) * 0.01, 1e-12)
        trend = (
            "不适用（单点）" if len(y_values) == 1 else
            "总体上升" if fitted_change > 0.25 * scale
            else "总体下降" if fitted_change < -0.25 * scale
            else "未见明显单调变化"
        )
        profiles.append({
            "name": str(legends.get(index) or f"序列 {index + 1}"),
            "stats": stats,
            "x_min": min(x_values),
            "x_max": max(x_values),
            "first_half_mean": first_half,
            "second_half_mean": second_half,
            "linear_fitted_change": fitted_change,
            "trend": trend,
            "x": x_values,
            "y": y_values,
        })
    return profiles


def _format_component(value: Mapping[str, Any] | None, label: str) -> str:
    if value is None:
        return f"{label}：不适用（本图为单对象分析）"
    return (
        f"{label}：{value.get('name', '未记录')}"
        f"（组件ID：{value.get('component_id', '未记录')}；"
        f"角色：{value.get('role', '未记录')}；"
        f"索引/原子组：{value.get('selection', '未记录')}）"
    )


def _format_selections(selections: Mapping[str, Any]) -> str:
    labels = {
        "fit": "拟合对象",
        "measured": "测量对象",
        "reported_by": "报告粒度",
        "surface": "表面选择",
        "output": "输出选择",
        "reference_group": "氢键参考组",
        "target_group": "氢键目标组",
        "atoms": "原子定义",
        "object_a": "对象A选择",
        "object_b": "对象B选择",
        "cutoff": "接触阈值",
        "covariance_fit": "协方差拟合组",
        "covariance_analysis": "协方差分析组",
        "projection": "投影组",
        "matrix_selection": "矩阵选择",
        "trajectory_preprocess_fit": "轨迹预处理拟合组",
        "legacy_atom_selection": "旧版原子选择",
    }
    def display(value: Any) -> str:
        if is_metadata_reference(value):
            return (
                f"引用 canonical evidence（sha256={value.get('sha256', '未记录')}；"
                f"source={value.get('source', '未记录')}）"
            )
        if isinstance(value, (Mapping, list, tuple)):
            return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return str(value)

    parts = [
        f"{labels.get(str(key), str(key))}={display(value)}"
        for key, value in selections.items()
        if value not in (None, "", "未记录")
    ]
    return "；".join(parts) if parts else "旧版元数据未记录"


def _recorded_time_range(
    data: Mapping[str, Any] | None,
    xlabel: str,
    metadata: Mapping[str, Any],
) -> str:
    if data and _is_time_axis(xlabel) and data.get("columns"):
        raw = _finite(data["columns"][0])
        if raw:
            converted, unit = _time_values(raw, xlabel)
            return f"{min(converted):.4g}–{max(converted):.4g} {unit}（由数值文件实测）"
    configured = _mapping(metadata.get("time_range"))
    start = configured.get("start_ns", configured.get("start"))
    end = configured.get("end_ns", configured.get("end"))
    if start is not None or end is not None:
        return (
            f"{start if start is not None else '轨迹首帧'}–"
            f"{end if end is not None else '轨迹末帧'} ns（分析配置）"
        )
    return "旧版元数据未记录，且源文件横轴不是时间"


def _contextual_title(
    kind: str,
    source: Path | None,
    metadata: Mapping[str, Any],
) -> tuple[str, str]:
    stem = source.stem.casefold() if source is not None else ""
    object_a = _mapping(metadata.get("object_a"))
    object_b = _mapping(metadata.get("object_b"))
    a_name = str(object_a.get("name") or "所选对象")
    b_name = str(object_b.get("name") or "所选对象")
    if kind == "protein_rmsd" and stem == "complex":
        return "受体 + 主配体（legacy Complex）RMSD", "Legacy Complex (receptor + primary ligand) RMSD"
    if kind == "protein_rmsd" and "calpha" in stem:
        if "backbone_aligned" in stem:
            return (f"{a_name} Cα RMSD（主链拟合）",
                    f"{a_name} C-alpha RMSD (backbone-aligned)")
        return (f"{a_name} Cα RMSD（自身拟合，旧版定义）",
                f"{a_name} C-alpha RMSD (self-aligned)")
    if kind == "ligand_rmsd":
        return f"{a_name} 重原子 RMSD（受体拟合后）", f"{a_name} heavy-atom RMSD after receptor fitting"
    if kind == "rmsf":
        if "positional" in stem or "by_ligand" in stem:
            return (
                f"{a_name} 受体拟合后位置 RMSF（内柔性、姿势和相对平移）",
                f"{a_name} receptor-aligned positional RMSF (internal, pose and relative translation)",
            )
        if "internal" in stem:
            return f"{a_name} 自身拟合内部 RMSF", f"{a_name} self-aligned internal RMSF"
        suffix = "逐原子 RMSF" if "atoms" in stem else "逐残基 RMSF"
        return f"{a_name}{suffix}", f"{a_name} RMSF"
    if kind == "gyration":
        return f"{a_name}回转半径 Rg", f"{a_name} radius of gyration"
    if kind == "sasa":
        observable_type = str(_mapping(metadata.get("selections")).get("observable_type") or "")
        if observable_type == "isolated_ligand_sasa":
            return f"{a_name}孤立配体 SASA", f"{a_name} isolated-ligand SASA"
        if observable_type == "isolated_receptor_sasa":
            return f"{a_name}孤立受体 SASA", f"{a_name} isolated-receptor SASA"
        if observable_type == "complex_context_sasa":
            return f"{a_name}复合物环境 SASA", f"{a_name} complex-context SASA"
        return f"{a_name}溶剂可及表面积 SASA", f"{a_name} solvent-accessible surface area"
    if kind == "hbond":
        if "distance_distribution" in stem:
            subtype, subtype_en = "氢键供体–受体距离分布", "donor-acceptor distance distribution"
        elif "angle_distribution" in stem:
            subtype, subtype_en = "氢键角度分布", "hydrogen-bond angle distribution"
        else:
            subtype, subtype_en = "氢键数量", "hydrogen-bond count"
        return f"{a_name}–{b_name}{subtype}", f"{a_name}-{b_name} {subtype_en}"
    if kind == "distance":
        return (
            f"{a_name}–{b_name}质心距离（COM）",
            f"{a_name}-{b_name} center-of-mass distance (COM)",
        )
    if kind == "contacts":
        if "contact_count" in stem:
            subtype, subtype_en = "接触数", "contact count"
        else:
            subtype, subtype_en = "最小原子间距离", "minimum interatomic distance"
        return f"{a_name}–{b_name}{subtype}", f"{a_name}-{b_name} {subtype_en}"
    return (
        FIGURE_TITLES.get(kind, FIGURE_TITLES["generic"]),
        FIGURE_TITLES_EN.get(kind, FIGURE_TITLES_EN["generic"]),
    )


def _matrix_observation(
    kind: str,
    source: Path | None,
    record: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    supplied = _mapping(record.get("matrix_summary"))
    if supplied:
        summary = supplied
    elif source is None or not source.is_file():
        return None, None
    else:
        try:
            import numpy as np
            if kind == "dccm":
                from .matrices import dccm_from_covariance, read_gmx_ascii_covariance
                matrix = dccm_from_covariance(read_gmx_ascii_covariance(source))
            elif kind == "residue_matrix":
                from .matrices import parse_xpm_matrix
                matrix = parse_xpm_matrix(source)
            else:
                return None, None
            array = np.asarray(matrix, dtype=float)
            if array.ndim != 2 or not array.size:
                return None, None
            if array.shape[0] == array.shape[1] and array.shape[0] > 1:
                values = array[~np.eye(array.shape[0], dtype=bool)]
            else:
                values = array.ravel()
            values = values[np.isfinite(values)]
            if not values.size:
                return None, None
            summary = {
                "rows": int(array.shape[0]),
                "columns": int(array.shape[1]),
                "minimum": float(np.min(values)),
                "maximum": float(np.max(values)),
                "mean": float(np.mean(values)),
                "median": float(np.median(values)),
            }
            if kind == "dccm":
                summary.update({
                    "mean_absolute_correlation": float(np.mean(np.abs(values))),
                    "fraction_ge_0_5": float(np.mean(values >= 0.5)),
                    "fraction_le_minus_0_5": float(np.mean(values <= -0.5)),
                })
        except (ImportError, OSError, ValueError, IndexError) as exc:
            return None, f"矩阵数值未能解析：{exc}"
    if kind == "dccm":
        text = (
            f"矩阵为 {summary.get('rows', summary.get('residues', '未知'))}×"
            f"{summary.get('columns', summary.get('residues', '未知'))}；"
            f"非对角元素范围 {_format(summary.get('minimum', summary.get('max_anticorrelation')))}–"
            f"{_format(summary.get('maximum', summary.get('max_positive_correlation')))}，"
            f"平均绝对相关系数 {_format(summary.get('mean_absolute_correlation'))}。"
        )
        if summary.get("fraction_ge_0_5") is not None:
            text += (
                f" |Cij| 阈值未用于下结论；仅供复核，Cij≥0.5 的非对角元素占 "
                f"{float(summary['fraction_ge_0_5']) * 100:.1f}%，Cij≤−0.5 占 "
                f"{float(summary.get('fraction_le_minus_0_5', 0)) * 100:.1f}%。"
            )
        text += " 这些是相关描述，不能据此推断动态通信的方向或因果。"
        return summary, text
    return summary, (
        f"矩阵为 {summary.get('rows', '未知')}×{summary.get('columns', '未知')}；"
        f"非对角距离均值 {_format(summary.get('mean'))} nm，中位数 "
        f"{_format(summary.get('median'))} nm，范围 "
        f"{_format(summary.get('minimum'))}–{_format(summary.get('maximum'))} nm。"
        " 未提供残基编号映射时不点名具体残基对，也不把几何距离解释为相互作用能。"
    )


def _data_observation(
    kind: str,
    source: Path | None,
    data: Mapping[str, Any] | None,
    profiles: Sequence[Mapping[str, Any]],
    stability: Mapping[str, Any] | None,
    metadata: Mapping[str, Any],
    record: Mapping[str, Any],
    *,
    distribution: bool,
) -> tuple[str, str, dict[str, Any] | None]:
    matrix_summary, matrix_text = _matrix_observation(kind, source, record)
    if matrix_text:
        return matrix_text, "matrix_cells", matrix_summary
    if data is None or not profiles:
        return (
            "没有可读取的数值序列，因此本图只报告方法、对象和数据来源，不生成趋势、范围或机制性结论。",
            "unavailable",
            None,
        )
    stem = source.stem.casefold() if source is not None else ""
    primary = profiles[0]
    stats = _mapping(primary.get("stats"))
    y_unit = str(_mapping(metadata.get("units")).get("y") or _axis_unit(str(data.get("ylabel", ""))))
    unit_suffix = "" if y_unit in {"", "XVG 未单独标注", "无量纲索引"} else f" {y_unit}"
    n = int(float(stats.get("n_points", stats.get("n_frames", 0))))
    if n == 1 and _is_time_axis(str(data.get("xlabel", ""))):
        value = primary["y"][0]
        return (
            f"单帧结构描述值 {_format(value)}{unit_suffix}（n=1）。"
            "没有时间维度，均值、标准差、占有率、趋势和稳定性判断均不适用。",
            "snapshot", {"value": value, "n_frames": 1},
        )

    if kind == "rmsf":
        points = sorted(
            zip(primary["x"], primary["y"]), key=lambda pair: pair[1], reverse=True
        )[:3]
        peaks = "、".join(
            f"{_format(x_value)}（{_format(y_value)}{unit_suffix}）"
            for x_value, y_value in points
        )
        return (
            f"共报告 {n} 个位置；RMSF 中位数 {_format(stats.get('median'))}{unit_suffix}，"
            f"四分位范围 {_format(stats.get('q1'))}–{_format(stats.get('q3'))}{unit_suffix}，"
            f"全范围 {_format(stats.get('min'))}–{_format(stats.get('max'))}{unit_suffix}。"
            f"数值最高的三个横轴位置为 {peaks or '未解析'}。"
            "这些位置是当前轨迹与拟合定义下的波动峰，不代表统计显著差异，也不能单独归因于配体、突变或功能。",
            "residue_or_atom_positions",
            None,
        )

    if kind == "pca":
        x_values = _finite(primary.get("x", []))
        y_values = _finite(primary.get("y", []))
        return (
            f"共绘制 {min(len(x_values), len(y_values))} 个已采样构象；PC1 范围 "
            f"{_format(min(x_values))}–{_format(max(x_values))}，PC2 范围 "
            f"{_format(min(y_values))}–{_format(max(y_values))}。"
            "该文件未把时间作为独立数值列写出，因此仅凭本图不能给出状态转移发生时间；"
            "点云分离或跨度也不能单独证明存在离散动力学状态。",
            "sampled_conformations",
            None,
        )

    if kind == "pca_eigenvalues":
        values = [max(0.0, value) for value in _finite(primary.get("y", []))]
        total = sum(values)
        first_fraction = values[0] / total if total > 0 and values else None
        first_two = sum(values[:2]) / total if total > 0 else None
        contribution = (
            f"；在当前文件包含的谱内，PC1 占 {first_fraction * 100:.1f}%，"
            f"PC1+PC2 占 {first_two * 100:.1f}%"
            if first_fraction is not None and first_two is not None else ""
        )
        return (
            f"文件包含 {len(values)} 个特征值，范围 "
            f"{_format(min(values)) if values else '未解析'}–"
            f"{_format(max(values)) if values else '未解析'}{unit_suffix}{contribution}。"
            "横轴为特征向量序号，不是时间，因此不执行平台或漂移判定。"
            "贡献率只相对于此文件实际列出的特征值之和计算。",
            "eigenmodes",
            {"pc1_fraction": first_fraction, "pc1_pc2_fraction": first_two},
        )

    if kind == "clustering":
        pairs = sorted(
            zip(primary["x"], primary["y"]), key=lambda pair: pair[1], reverse=True
        )
        total = sum(max(0.0, value) for _, value in pairs)
        largest = pairs[0] if pairs else None
        fraction = max(0.0, largest[1]) / total if largest and total > 0 else None
        return (
            f"共记录 {len(pairs)} 个簇；最大簇编号 "
            f"{_format(largest[0]) if largest else '未解析'}，大小 "
            f"{_format(largest[1]) if largest else '未解析'}"
            f"{f'（占所列簇帧数 {fraction * 100:.1f}%）' if fraction is not None else ''}。"
            "横轴是 Cluster # 而非时间，不执行稳定性/漂移判断；簇数和占比依赖所用算法及截断值。",
            "clusters",
            {"largest_cluster_fraction": fraction},
        )

    if kind == "free_energy_landscape":
        basins = list(record.get("basins") or [])
        basin_text = ""
        if basins:
            shown = basins[:3]
            basin_text = " 已解析盆地：" + "；".join(
                f"{item.get('rank')}（占比约 {float(item.get('population', 0)) * 100:.1f}%，"
                f"ΔG={_format(item.get('delta_g_kj_mol'))} kJ/mol）"
                for item in shown
            ) + "。"
        else:
            basin_text = " 未提供可核验的盆地统计，因此不虚构盆地数、占比或能垒。"
        return (
            f"PC1 范围 {_format(min(primary['x']))}–{_format(max(primary['x']))}，"
            f"PC2 范围 {_format(min(primary['y']))}–{_format(max(primary['y']))}。"
            + basin_text
            + "该量是当前有限轨迹在所选坐标上的相对构象自由能，不是结合自由能，也不能据此推断因果通路。",
            "sampled_probability_surface",
            {"reported_basins": len(basins)},
        )

    histogram_source = kind == "hbond" and (
        "distance_distribution" in stem or "angle_distribution" in stem
    )
    if histogram_source:
        peak_index = max(range(len(primary["y"])), key=lambda idx: primary["y"][idx])
        return (
            f"分布横轴覆盖 {_format(min(primary['x']))}–{_format(max(primary['x']))} "
            f"{_axis_unit(str(data.get('xlabel', '')))}；最高分布箱位于约 "
            f"{_format(primary['x'][peak_index])} {_axis_unit(str(data.get('xlabel', '')))}。"
            "该峰只描述被识别氢键的几何分布；未计算逐供体–受体对占有率或连续寿命时，不称其为“稳定氢键”。",
            "histogram_bins",
            None,
        )

    non_temporal = str(stats.get("temporal_semantics") or "").upper() == "NON_TEMPORAL"
    if non_temporal:
        core = (
            f"原始数据含 {n} 个有限点，均值 {_format(stats.get('mean'))}{unit_suffix}，"
            f"标准差 {_format(stats.get('std'))}{unit_suffix}，中位数 "
            f"{_format(stats.get('median'))}{unit_suffix}，范围 "
            f"{_format(stats.get('min'))}–{_format(stats.get('max'))}{unit_suffix}。"
            "横轴不是时间；这些是描述性点统计，不生成自相关、有效样本数或时间置信区间。"
        )
    else:
        core = (
            f"原始序列含 {n} 个有限值，均值 {_format(stats.get('mean'))}{unit_suffix}，"
            f"标准差 {_format(stats.get('std'))}{unit_suffix}，中位数 "
            f"{_format(stats.get('median'))}{unit_suffix}，范围 "
            f"{_format(stats.get('min'))}–{_format(stats.get('max'))}{unit_suffix}；"
            f"考虑帧间自相关的均值 95% 区间为 "
            f"{_format(stats.get('ci95_low'))}–{_format(stats.get('ci95_high'))}{unit_suffix}，"
            f"有效样本数估计 {_format(stats.get('effective_samples'))}/{n}。"
        )
    if not non_temporal and _is_time_axis(str(data.get("xlabel", ""))):
        core += (
            f" 前半段/后半段均值分别为 {_format(primary.get('first_half_mean'))}/"
            f"{_format(primary.get('second_half_mean'))}{unit_suffix}，"
            f"线性拟合横跨全区间的变化量为 "
            f"{_format(primary.get('linear_fitted_change'))}{unit_suffix}"
            f"（{primary.get('trend')}）。"
        )
    if distribution:
        core = "本概率分布对应的原始时间序列：" + core

    if len(profiles) > 1:
        comparisons = "；".join(
            f"{item.get('name')} 均值 {_format(_mapping(item.get('stats')).get('mean'))}"
            f"{unit_suffix}、范围 {_format(_mapping(item.get('stats')).get('min'))}–"
            f"{_format(_mapping(item.get('stats')).get('max'))}{unit_suffix}"
            for item in profiles[:8]
        )
        core += f" 各对象序列分别为：{comparisons}。"
    if stability:
        core += (
            " 描述性窗口诊断为："
            f"{stability.get('interpretation', 'no definitive plateau/convergence claim')}。"
        )

    if kind in {"protein_rmsd", "ligand_rmsd"}:
        core += " RMSD 只量化相对参考构象的偏移；平台不等于热力学收敛，升高也不单独证明解离或失活。"
    elif kind == "gyration":
        core += " Rg 只描述整体质量分布/紧凑性；其升降不能单独判定结构稳定性。"
    elif kind == "sasa":
        core += " SASA 变化只描述所选表面的溶剂暴露；总 SASA 不区分具体口袋或疏水/亲水贡献。"
    elif kind == "hbond":
        nonzero = sum(value > 0 for value in primary["y"]) / len(primary["y"])
        core += (
            f" 至少检测到 1 个氢键的帧占 {nonzero * 100:.1f}%。"
            "这是对象组间总计数，不是逐氢键占有率或寿命，不能据此声称某一氢键稳定或具有因果作用。"
        )
    elif kind == "distance":
        core += " 这是两组质心距离，不是指定反应原子距离，也不能单独等同结合或解离。"
    elif kind == "contacts":
        atom_basis = str(metadata.get("atom_basis") or "not_recorded")
        basis_text = (
            "显式 all-atom fallback（重原子组不可用，结果仅为 SUSPECT）"
            if atom_basis in {"all_atom_fallback", "all-atom-fallback", "all_atom"}
            else "重原子几何"
            if atom_basis in {"heavy-atom", "heavy_atom", "heavy atoms"}
            else "未核验原子基准"
        )
        if "contact_count" in stem:
            nonzero = sum(value > 0 for value in primary["y"]) / len(primary["y"])
            core += (
                f" 至少 1 个阈值内接触的帧占 {nonzero * 100:.1f}%。"
                f"接触数由 provenance 记录的{basis_text}阈值定义，不是相互作用能。"
            )
        else:
            core += f" 该值是两组{basis_text}原子对的最小距离，不代表固定原子对，也不是相互作用能。"
    return core, "non_temporal" if non_temporal else "time_series", None


def analyze_figure(record: Mapping[str, Any]) -> dict[str, Any]:
    source_raw = record.get("source")
    source = Path(str(source_raw)) if source_raw else None
    kind = infer_figure_kind(source, record)
    distribution = str(record.get("kind", "")).lower() == "distribution"
    metadata = build_figure_metadata(record)
    stats: dict[str, Any] | None = None
    stability: dict[str, Any] | None = None
    data: dict[str, Any] | None = None
    profiles: list[dict[str, Any]] = []
    xlabel = ""
    ylabel = ""
    analysis_warning = ""
    if source is not None and source.is_file() and source.suffix.lower() == ".xvg":
        try:
            data = read_xvg(source)
            if kind in {"pca", "free_energy_landscape"}:
                data = pca_projection_data(data)
            xlabel, ylabel = str(data["xlabel"]), str(data["ylabel"])
            diagnostics = data.get("diagnostics", {})
            if isinstance(diagnostics, Mapping):
                rejected = int(diagnostics.get("rejected_row_count", 0) or 0)
                ragged = diagnostics.get("ragged_rows") or []
                nonfinite = diagnostics.get("nonfinite_values") or []
                time_axis_status = str(diagnostics.get("time_axis_status") or "UNKNOWN")
                if rejected:
                    reasons = sorted({
                        str(item.get("reason")) for item in diagnostics.get("rejected_rows", [])
                        if isinstance(item, Mapping) and item.get("reason")
                    })
                    analysis_warning = (
                        "MALFORMED_XVG_ROW/RAGGED_XVG_COLUMNS: rejected "
                        f"{rejected} scientific row(s)"
                        + (f" ({', '.join(reasons)})" if reasons else "")
                    )
                elif nonfinite:
                    analysis_warning = (
                        "NONFINITE_XVG_VALUE: scientific series contains "
                        f"{len(nonfinite)} NaN/Inf value(s)"
                    )
                if time_axis_status not in {"STRICTLY_INCREASING", "UNKNOWN", "NOT_APPLICABLE"}:
                    axis_warning = f"{time_axis_status}: scientific time axis is not strictly increasing"
                    analysis_warning = f"{analysis_warning}; {axis_warning}" if analysis_warning else axis_warning
            diagnostics = _mapping(data.get("diagnostics"))
            temporal_semantics = (
                "NON_TEMPORAL"
                if str(diagnostics.get("x_axis_semantics") or "").upper() == "NON_TEMPORAL"
                else "TIME_SERIES"
            )
            profiles = _series_profiles(data, temporal_semantics=temporal_semantics)
            if profiles:
                stats = dict(profiles[0]["stats"])
                histogram_source = kind == "hbond" and (
                    "distance_distribution" in source.stem.casefold()
                    or "angle_distribution" in source.stem.casefold()
                )
                if (
                    _is_time_axis(xlabel)
                    and kind not in {
                        "rmsf", "pca", "pca_eigenvalues",
                        "free_energy_landscape", "clustering",
                    }
                    and not histogram_source
                    and len(profiles[0]["y"]) >= 2
                ):
                    stability = stability_estimate(
                        data["columns"][0], data["columns"][1], xlabel
                    )
        except (OSError, ValueError, IndexError) as exc:
            analysis_warning = str(exc)
    units = _mapping(metadata.get("units"))
    units.setdefault("x", _axis_unit(xlabel) if xlabel else "未记录")
    units.setdefault("y", _axis_unit(ylabel) if ylabel else "未记录")
    units["x_label"] = xlabel or "未记录"
    units["y_label"] = ylabel or "未记录"
    metadata["units"] = units
    metadata["time_range"]["display"] = _recorded_time_range(data, xlabel, metadata)

    inferred_title, inferred_title_en = _contextual_title(kind, source, metadata)
    title = str(record.get("title") or inferred_title)
    title_en = inferred_title_en
    if distribution:
        title += "概率分布"
        title_en += " distribution"

    reference = _mapping(metadata.get("reference"))
    reference_text = "；".join(
        str(value) for value in reference.values() if value not in (None, "")
    ) or "旧版元数据未记录"
    caption_parts = [
        f"该图展示{title}",
        _format_component(_mapping(metadata.get("object_a")), "对象A"),
        _format_component(
            _mapping(metadata.get("object_b")) if metadata.get("object_b") else None,
            "对象B",
        ),
        f"方法：{metadata.get('method', '未记录')}",
        f"原子/索引选择：{_format_selections(_mapping(metadata.get('selections')))}",
        f"参考与拟合：{reference_text}",
        f"分析时间区间：{metadata['time_range']['display']}",
        f"坐标：X={xlabel or '未记录'}（{units['x']}），Y={ylabel or '未记录'}（{units['y']}）",
        f"本指标回答：{metadata.get('question')}",
    ]
    if source is not None:
        caption_parts.append(f"数值来源：`{source.name}`")
    if kind in {
        "temperature", "pressure", "density", "potential_energy",
        "total_energy", "kinetic_energy", "conserved_energy", "volume",
    }:
        source_label = str(metadata.get("statistics_source") or "not_recorded")
        caption_parts.append(
            "热力学主统计来源：gmx energy/EDR"
            if source_label == "gmx_energy_edr"
            else "热力学主统计来源：XVG 描述性近似（非 EDR full precision）"
            if source_label == "python_xvg_approximation"
            else f"热力学主统计来源：{source_label}"
        )
    caption = "；".join(caption_parts) + f"。 English caption: {title_en}."

    observation, statistical_basis, derived_summary = _data_observation(
        kind, source, data, profiles, stability, metadata, record,
        distribution=distribution,
    )
    if statistical_basis == "snapshot" and profiles:
        stats = {
            "value": float(profiles[0]["y"][0]),
            "n_frames": 1,
            "n_points": 1,
            "temporal_semantics": "SNAPSHOT",
        }
        metadata["temporal_semantics"] = "SNAPSHOT"
    elif stats and stats.get("temporal_semantics"):
        metadata["temporal_semantics"] = stats["temporal_semantics"]
    narrative_stats = (
        stats if statistical_basis in {"time_series", "non_temporal"} else None
    )
    narrative = _narrative(
        kind, narrative_stats, stability, distribution=distribution
    )
    narrative["analysis"] = observation
    if kind in {
        "temperature", "pressure", "density", "potential_energy",
        "total_energy", "kinetic_energy", "conserved_energy", "volume",
    }:
        source_label = str(metadata.get("statistics_source") or "not_recorded")
        if source_label == "gmx_energy_edr":
            narrative["analysis"] += (
                " 主统计来自 gmx energy 对 EDR 的 Average/Err.Est./RMSD/Tot-Drift 证据；"
                "本图 XVG 的均值和区间仅作为时间序列描述统计。"
            )
        else:
            narrative["analysis"] += (
                " 当前只能把 XVG 解析结果作为描述性近似，不能称为 EDR full precision。"
            )
    if analysis_warning:
        narrative["analysis"] += f" 数值读取警告：{analysis_warning}"
    return {
        "title": title,
        "title_en": title_en,
        "kind": kind,
        "caption": caption,
        "figure_metadata": metadata,
        "stats": stats,
        "series_profiles": [
            {
                key: value for key, value in profile.items()
                if key not in {"x", "y"}
            }
            for profile in profiles
        ],
        "statistical_basis": statistical_basis,
        "derived_summary": derived_summary,
        "stability": stability,
        "xlabel": xlabel,
        "ylabel": ylabel,
        "analysis_warning": analysis_warning,
        "xvg_diagnostics": dict(data.get("diagnostics", {})) if isinstance(data, Mapping) else {},
        "embedded_key_result": str(record.get("key_result") or ""),
        "analysis_files": dict(record.get("analysis_files") or {}),
        **narrative,
    }


def _support_files(inputs: Mapping[str, Any], key: str) -> list[Path]:
    support = inputs.get("support_files", {})
    if not isinstance(support, Mapping):
        return []
    values = support.get(key, [])
    if isinstance(values, str):
        values = [values]
    return [Path(str(value)) for value in values if str(value)]


def extract_simulation_summary(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Extract only explicitly recorded MDP/log/coordinate values."""
    summary: dict[str, Any] = {
        "topology_tpr": inputs.get("topology") or "未找到",
        "trajectory": inputs.get("trajectory") or "未找到",
        "energy_edr": inputs.get("energy") or "未找到",
        "coordinates": inputs.get("coordinates") or "未找到",
        "ligands": ", ".join(inputs.get("ligand_resnames", [])) or "未识别",
    }
    mdp_values: dict[str, str] = {}
    for path in _support_files(inputs, "mdp")[:3]:
        try:
            for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
                clean = raw.split(";", 1)[0].strip()
                if "=" not in clean:
                    continue
                key, value = clean.split("=", 1)
                mdp_values.setdefault(key.strip().lower(), value.strip())
        except OSError:
            continue
    mapping = {
        "integrator": "integrator",
        "time_step_ps": "dt",
        "nsteps": "nsteps",
        "target_temperature_K": "ref_t",
        "target_pressure_bar": "ref_p",
        "electrostatics": "coulombtype",
        "coulomb_cutoff_nm": "rcoulomb",
        "vdw_cutoff_nm": "rvdw",
        "constraints": "constraints",
        "temperature_coupling": "tcoupl",
        "pressure_coupling": "pcoupl",
    }
    for output_key, mdp_key in mapping.items():
        summary[output_key] = mdp_values.get(mdp_key, "未记录")
    dt = mdp_values.get("dt")
    nsteps = mdp_values.get("nsteps")
    try:
        summary["planned_time_ns"] = float(dt) * float(nsteps) / 1000.0
    except (TypeError, ValueError):
        summary["planned_time_ns"] = "未记录"

    log_text = ""
    for path in _support_files(inputs, "log")[:5]:
        try:
            log_text += "\n" + path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    patterns = {
        "gromacs_version": r"GROMACS version:\s*([^\r\n]+)",
        "performance_ns_per_day": r"Performance:\s*([0-9.Ee+-]+)\s+([0-9.Ee+-]+)",
        "openmp_threads": r"Using\s+(\d+)\s+OpenMP thread",
    }
    for key, pattern in patterns.items():
        matches = re.findall(pattern, log_text, flags=re.IGNORECASE)
        if matches:
            value = matches[-1]
            summary[key] = value[0] if isinstance(value, tuple) else value
        else:
            summary[key] = "未记录"
    summary["lincs_warnings"] = len(re.findall(r"\bLINCS WARNING\b", log_text, flags=re.IGNORECASE))
    summary["normal_termination"] = bool(
        re.search(r"Finished mdrun|Performance:", log_text, flags=re.IGNORECASE)
    ) if log_text else "未记录"
    return summary


def _compact_warning(value: Any, *, limit: int = 360) -> str:
    """Keep the affected object and useful error while dropping tool banners."""
    text = str(value or "").strip()
    donor_target = re.search(
        r"receptor-([^\s:]+)\s+hydrogen bonds skipped:.*?"
        r"(?:no detectable donor or acceptor|no donors?.*?no acceptors?)",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if donor_target:
        return (
            f"hbond：受体–{donor_target.group(1)} 已跳过；"
            "目标组化学组成中无 GROMACS 可识别的供体/受体原子"
        )
    cleaned_lines: list[str] = []
    skip_patterns = (
        r"^\s*[-=]{5,}\s*$",
        r"^\s*GROMACS(?:\s*:|\s+version|\s+-)",
        r"^\s*(?:Executable|Data prefix|Working dir|Command line|Copyright|"
        r"Contributors|Current\s+dir|MPI library|GPU support)\b",
        r"^\s*(?:Program|Source file|Function):",
        r"^\s*For more information and tips",
    )
    for raw in text.splitlines():
        line = raw.strip()
        if not line or any(re.search(pattern, line, re.IGNORECASE) for pattern in skip_patterns):
            continue
        cleaned_lines.append(line)
    cleaned = re.sub(r"\s+", " ", " ".join(cleaned_lines)).strip()
    for pattern in (
        r"(?:Fatal error|Error in user input|Inconsistency in user input):\s*(.+)",
        r"(Missing optional output:\s*.+)",
        r"(No such file or directory.*)",
    ):
        match = re.search(pattern, cleaned, flags=re.IGNORECASE)
        if match:
            prefix = text.split(":", 1)[0].strip()
            cleaned = f"{prefix}：{match.group(1).strip()}" if prefix else match.group(1).strip()
            break
    if len(cleaned) > limit:
        cleaned = cleaned[:limit].rstrip(" ,;:") + "…"
    return cleaned or "未记录具体错误摘要"


def _capability_rows(
    inputs: Mapping[str, Any],
    selected: Sequence[str],
    produced: Sequence[str],
    warnings: Sequence[str],
    outcomes: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, str]]:
    produced_text = "\n".join(str(item).lower() for item in produced)
    warning_text = "\n".join(str(item) for item in warnings)
    rows: list[dict[str, str]] = []
    requirements = {
        "rmsd": ("TPR + 轨迹", "补充匹配的 .tpr 与 .xtc/.trr", "不影响能量文件检查"),
        "rmsf": ("TPR + 拟合轨迹", "补充匹配轨迹并生成蛋白/Cα组", "不影响热力学分析"),
        "gyration": ("TPR + 轨迹", "补充匹配轨迹", "不影响 RMSD"),
        "sasa": ("TPR + 轨迹", "补充匹配轨迹和有效选择组", "不影响能量分析"),
        "hbond": ("TPR + 轨迹 + 配体组", "提供含氢拓扑并在界面确认配体", "不影响蛋白整体分析"),
        "distance": ("TPR + 轨迹 + 两个对象组", "确认受体和各配体索引组", "不影响单对象结构分析"),
        "contacts": ("TPR + 轨迹 + 两个对象组", "确认受体和各配体索引组", "不影响单对象结构分析"),
        "pca": ("TPR + 拟合轨迹", "补充足够长度轨迹", "不影响基础 RMSD"),
        "free_energy_landscape": (
            "PC1/PC2 投影", "先成功运行 Backbone PCA 并生成 pc1_pc2.xvg",
            "不影响 PCA 以外的基础结构分析",
        ),
        "free_energy_basins": (
            "PC1/PC2 投影", "先成功运行 Backbone PCA 并生成 pc1_pc2.xvg",
            "不影响已生成的普通 PCA/结构图",
        ),
        "clustering": ("TPR + 拟合轨迹", "补充足够长度轨迹", "不影响基础分析"),
        "dccm": ("Cα组 + 协方差输出", "提供蛋白 Cα 组并确认 gmx covar 可用", "不影响其他图"),
        "residue_contact_matrix": (
            "受体组 + 残基平均最小距离 XPM", "确认 gmx mdmat 可用并生成 XPM",
            "不影响逐配体接触时间序列",
        ),
        "trajectory_animation": (
            "TPR + 拟合轨迹 + ImageIO/私有 FFmpeg",
            "在分析环境区域执行自动下载/修复并重新运行",
            "不影响数值分析和静态图",
        ),
    }
    directory_alias = {
        "gyration": "gyration",
        "hbond": "hbond",
        "pca": "pca",
        "free_energy_landscape": "free_energy_landscape",
        "free_energy_basins": "free_energy_landscape",
        "residue_contact_matrix": "residue_mean_smallest_distance",
        "trajectory_animation": "trajectory_overview",
    }
    for name in selected:
        expected = directory_alias.get(name, name)
        named_outcomes = [
            item for item in outcomes if str(item.get("analysis")) == name
        ]
        completed = (
            expected in produced_text
            or any(item.get("status") == "produced" for item in named_outcomes)
        )
        required, supplement, impact = requirements.get(
            name, ("相应轨迹和工具", "补充该分析所需文件或可选软件", "不影响其他已完成项目")
        )
        matching_warnings = [
            line for line in warning_text.splitlines()
            if name in line.lower()
            or (name == "hbond" and "hydrogen bond" in line.lower())
        ]
        donor_skips = [
            line for line in matching_warnings
            if re.search(
                r"no detectable donor or acceptor|no donors?.*no acceptors?",
                line,
                flags=re.IGNORECASE,
            )
        ]
        not_applicable = [
            item for item in named_outcomes
            if item.get("status") == "not-applicable"
        ]
        upstream_missing = [
            item for item in named_outcomes
            if item.get("status") == "upstream-missing"
        ]
        if (
            not completed and named_outcomes
            and len(not_applicable) == len(named_outcomes)
        ):
            status = "不适用/已跳过（化学组成不支持）"
            reason = "；".join(
                f"{item.get('target', '目标')}："
                f"{_compact_warning(item.get('reason') or '化学组成不支持该分析')}"
                for item in not_applicable
            )
            fix = "无需安装修复；若预期应适用，请复核质子化状态、原子组成和选择组"
        elif (
            not completed and named_outcomes
            and len(upstream_missing) == len(named_outcomes)
        ):
            status = "上游缺失/已跳过"
            reason = "；".join(
                f"{item.get('target', '目标')}："
                f"{_compact_warning(item.get('reason') or '上游输出缺失')}"
                for item in upstream_missing
            )
            fix = supplement
        elif name == "hbond" and not completed and donor_skips and len(donor_skips) == len(matching_warnings):
            status = "不适用/已跳过（化学组成不支持）"
            reason = "；".join(_compact_warning(item) for item in donor_skips)
            fix = "无需安装修复；若预期应成键，请复核质子化状态、氢原子和选择组"
        elif completed:
            status, reason, fix = "完成", "", ""
        else:
            status = "跳过/失败"
            if name in {"free_energy_landscape", "free_energy_basins"} and "pc1_pc2" not in produced_text:
                pca_reason = next(
                    (_compact_warning(line) for line in warning_text.splitlines()
                     if "pca" in line.lower()),
                    "未生成 `pc1_pc2.xvg`",
                )
                reason = f"上游 Backbone PCA 投影缺失：{pca_reason}"
            else:
                reason = (
                    _compact_warning(matching_warnings[0])
                    if matching_warnings else required
                )
            fix = supplement
        rows.append({
            "analysis": name,
            "status": status,
            "missing_or_reason": reason,
            "how_to_fix": fix,
            "impact": "" if completed else impact,
        })
    if not inputs.get("energy"):
        rows.append({
            "analysis": "temperature/pressure/density/energy",
            "status": "跳过",
            "missing_or_reason": "缺少 .edr，无法从坐标推断热力学量",
            "how_to_fix": "提供与轨迹对应的生产期 .edr",
            "impact": "不影响结构轨迹分析，但不能确认热力学稳定性",
        })
    advanced = (
        ("MM/PBSA/MM/GBSA", "需要 gmx_MMPBSA/AmberTools、拓扑和采样帧"),
        ("口袋/通道", "需要 POVME/MDpocket/fpocket/CAVER/MOLE/HOLE 及用户定义口袋"),
        ("增强采样", "需要 umbrella/SMD/metadynamics 专用窗口或 COLVAR/HILLS 数据"),
        ("QM/MM", "需要明确 QM/MM 输出、反应坐标与能量文件"),
    )
    for name, reason in advanced:
        rows.append({
            "analysis": name, "status": "未自动执行", "missing_or_reason": reason,
            "how_to_fix": "在项目中补充专用输入并安装对应可选工具",
            "impact": "不影响经典 MD 基础分析；报告不会伪造该结果",
        })
    return rows


def _write_dict_table(data: Mapping[str, Any], csv_path: Path, md_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    handle = io.StringIO(newline="")
    writer = csv.writer(handle)
    writer.writerow(["parameter", "value"])
    writer.writerows((key, value) for key, value in data.items())
    atomic_write_bytes(csv_path, handle.getvalue().encode("utf-8-sig"))
    lines = ["| 参数 | 值 |", "|---|---|"]
    lines.extend(f"| {key} | {str(value).replace('|', '/')} |" for key, value in data.items())
    atomic_write_bytes(md_path, ("\n".join(lines) + "\n").encode("utf-8"))


def _pca_confidence_report_lines(diagnostics: Mapping[str, Any]) -> list[str]:
    """Format explicit raw PCA metrics beside the AutoGMX policy assessment."""

    assessment = _mapping(diagnostics.get("PCAConfidenceAssessment"))
    if not assessment:
        return []
    raw_metrics = _mapping(assessment.get("raw_metrics"))
    raw_json = json.dumps(dict(raw_metrics), ensure_ascii=False, sort_keys=True)
    return [
        "- PCA confidence type: `AUTOGMX_HEURISTIC`; these policy thresholds are not universal convergence criteria.",
        f"- PCA heuristic assessment: `{assessment.get('level', 'INSUFFICIENT_DATA')}`; policy `{assessment.get('policy_version', 'unrecorded')}`.",
        "- Raw PCA diagnostics: `" + raw_json.replace("`", "'") + "`.",
        "- Cosine content is a bad-sampling diagnostic; a low value does not prove convergence.",
        "- Projection orientation similarity is a heuristic and is not covariance eigenvector subspace overlap.",
    ]


def _markdown_html(markdown_text: str) -> str:
    try:
        import markdown

        body = markdown.markdown(markdown_text, extensions=["tables", "fenced_code"])
    except ImportError:
        body = "<pre>" + html.escape(markdown_text) + "</pre>"
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>AutoGMX 分子动力学分析报告</title><style>"
        "body{font:15px/1.65 Arial,'Microsoft YaHei',sans-serif;max-width:1080px;"
        "margin:32px auto;padding:0 24px;color:#17212b}h1,h2{color:#0b5960}"
        "h2{margin-top:2.2rem;border-bottom:1px solid #d9e4e5;padding-bottom:.35rem}"
        "table{border-collapse:collapse;width:100%;font-size:13px}"
        "th,td{border:1px solid #ccd8da;padding:7px;text-align:left;vertical-align:top}"
        "th{background:#edf5f5}img{display:block;max-width:900px;width:100%;margin:16px auto}"
        "code{background:#eef2f3;padding:2px 4px}blockquote{border-left:4px solid #16858b;"
        "padding:.4rem 1rem;background:#f3f8f8;margin-left:0}.figure-analysis{margin-bottom:3rem}"
        "</style></head><body>" + body + "</body></html>"
    )


def _pdf_font_for_text(texts: Sequence[str]) -> str | None:
    """Find one installed font with glyphs for every character we will print."""
    from matplotlib import font_manager
    from matplotlib.ft2font import FT2Font

    required = {character for value in texts for character in value
                if not character.isspace()}
    preferred = ('Microsoft YaHei', 'SimHei', 'Noto Sans CJK SC',
                 'Arial Unicode MS')
    paths = []
    for family in preferred:
        try:
            paths.append(font_manager.findfont(family, fallback_to_default=False))
        except ValueError:
            pass
    paths.extend(entry.fname for entry in font_manager.fontManager.ttflist)
    for path in dict.fromkeys(paths):
        try:
            font = FT2Font(path)
            if all(font.get_char_index(ord(character)) for character in required):
                return path
        except (OSError, RuntimeError, ValueError):
            continue
    return None


def _pdf_wrap_lines(text: str, renderer: Any, font: Any, max_width: float) -> list[str]:
    """Wrap CJK and unbroken tokens by rendered width, preserving paragraphs."""
    lines = []
    widths = {}
    for paragraph in text.split('\n'):
        if not paragraph:
            lines.append('')
            continue
        current = ''
        current_width = 0.0
        for character in paragraph:
            if character not in widths:
                widths[character] = renderer.get_text_width_height_descent(
                    character, font, False,
                )[0]
            width = widths[character]
            if current and current_width + width > max_width * .96:
                lines.append(current.rstrip())
                current = character.lstrip()
                current_width = width if current else 0.0
            else:
                current += character
                current_width += width
        lines.append(current)
    return lines


def _write_pdf(
    report_path: Path,
    records: Sequence[Mapping[str, Any]],
    analyses: Sequence[Mapping[str, Any]],
    summary: Mapping[str, Any],
    big_thesis: Mapping[str, Any] | None = None,
) -> str | None:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.image as mpimg
        import matplotlib.pyplot as plt
        from matplotlib.font_manager import FontProperties
        from matplotlib.backends.backend_pdf import PdfPages
    except ImportError:
        return "matplotlib 不可用，PDF 报告未生成"
    frozen_summary = summary.get('frozen_summary_evidence')
    frozen_summary = frozen_summary if isinstance(frozen_summary, Mapping) else {}
    frozen_capability = frozen_summary.get('trajectory_capability')
    frozen_capability = frozen_capability if isinstance(frozen_capability, Mapping) else {}
    frozen_sources = frozen_summary.get('frame_sources')
    frozen_sources = frozen_sources if isinstance(frozen_sources, Sequence) else []
    frozen_pca = frozen_summary.get('pca_diagnostics')
    frozen_pca = frozen_pca if isinstance(frozen_pca, Mapping) else {}
    cover_lines = [
        *[f"{key}: {value}" for key, value in summary.get('report_identity', {}).items()],
        str(summary.get('legacy_warning') or ''), '',
        f"Trajectory: {summary.get('trajectory', 'not recorded')}",
        f"Topology: {summary.get('topology_tpr', 'not recorded')}",
        f"Ligands: {summary.get('ligands', 'not identified')}",
        f"GROMACS: {summary.get('gromacs_version', 'not recorded')}", '',
        "Important: conclusions apply only to the sampled trajectory, force field,",
        "protonation states and starting structure. An RMSD plateau alone does not",
        "prove complete convergence, biological activity or binding affinity.",
        '',
        (f"Frozen summary evidence: {frozen_summary.get('reason') or 'available'}"),
        ("Actual selected frames: " + str(
            frozen_capability.get('selected_frame_count', 'unknown/not recorded')
        )),
        "Trajectory capability reason: " + (_summary_component_reason(
            frozen_summary, "trajectory_capability") or "recorded"),
        "PCA association/status: " + json.dumps(
            frozen_summary.get("pca_associations") or [], ensure_ascii=False, sort_keys=True),
        "PCA usage: " + str(frozen_summary.get("pca_usage") or "unknown/not recorded"),
        "PCA reason: " + (_summary_component_reason(frozen_summary, "pca_diagnostics") or "recorded"),
        "Frame source reason: " + (_summary_component_reason(frozen_summary, "frame_sources") or "recorded"),
        ("Frozen PCA diagnostics: " + (
            json.dumps(frozen_pca, ensure_ascii=False, sort_keys=True)
            if frozen_pca else 'unknown/not recorded'
        )),
        *[
            "Frozen frame source: " + json.dumps(dict(row), ensure_ascii=False, sort_keys=True)
            for row in frozen_sources if isinstance(row, Mapping)
        ],
    ]
    sections_by_row = []
    for analysis in analyses:
        sections = [
            ('图注', analysis.get('caption', '')),
            ('结果分析', analysis.get('analysis', '')),
            ('科学意义', analysis.get('meaning', '')),
            ('需要结合的结果', analysis.get('related', '')),
            ('注意事项', analysis.get('caution', '')),
            ('冻结验证诊断（仅供排查）', analysis.get('validation_diagnostic', '')),
            ('完整冻结验证记录', analysis.get('validation_reference', '')),
        ]
        lines = [str(analysis.get('title', '分析结果')),
                 f"result_key: {analysis.get('result_key', '')}",
                 f"Status: {analysis.get('status', '')}"]
        lines.extend(f'{label}：{value}' for label, value in sections if value)
        status = analysis.get('status')
        stats = (analysis.get('diagnostic_statistics', {}) if status == 'SUSPECT'
                 else analysis.get('stats', {}) if status in {'SUCCESS', 'WARNING'} else {})
        if isinstance(stats, Mapping):
            basis = analysis.get('statistical_basis')
            count = stats.get('n_points', stats.get('n_frames'))
            scalars = []
            for key, value in stats.items():
                if type(value) not in (int, float) or not math.isfinite(value):
                    continue
                lowered = str(key).lower()
                if count == 1 and any(term in lowered for term in
                                      ('std', 'variance', 'var_', 'drift',
                                       'convergence', 'plateau', 'stability')):
                    continue
                if basis != 'time_series' and any(term in lowered for term in
                        ('time', 'ci95', 'acf', 'ess', 'effective_samples',
                         'autocorrelation', 'plateau', 'drift', 'convergence',
                         'stability', 'window')):
                    continue
                scalars.append(f'{key}: {value}')
            if scalars:
                label = ('诊断值（不用于科学结论）' if status == 'SUSPECT'
                         else '冻结标量统计')
                lines.append(f'{label}：' + '；'.join(scalars))
        sampling = analysis.get('sampling')
        if isinstance(sampling, Mapping):
            labels = (('total_frames', '总帧数'), ('selected_frames', '所选帧数'),
                      ('analyzed_frames', '分析帧数'), ('stride', '采样步长'))
            counts = [f'{label} {sampling[key]}' for key, label in labels
                      if type(sampling.get(key)) is int]
            if counts:
                lines.append('采样摘要：' + '；'.join(counts))
        if stats or sampling:
            lines.append('完整冻结统计与采样记录见 MD_analysis_report_trace.json。')
        if analysis.get('reason'):
            lines.append(f"Reason: {analysis['reason']}")
        if analysis.get('warnings'):
            lines.append(f"Warnings: {analysis['warnings']}")
        sections_by_row.append('\n\n'.join(lines))
    thesis_plots = [plot for plot in (big_thesis or {}).get('plots', [])
                    if isinstance(plot, Mapping) and Path(str(plot.get('png', ''))).is_file()]
    thesis_texts = []
    for plot in thesis_plots:
        png = Path(str(plot['png']))
        evidence = _mapping(plot.get('evidence'))
        thesis_texts.append('\n'.join([
            f"Big-thesis plot: {plot.get('title', png.stem)}",
            f"Metric: {str(plot.get('metric', 'unknown')).upper()}; unit: {plot.get('unit', 'unknown')}",
            f"Source points: {evidence.get('source_point_count', 'not recorded')}; "
            f"rendered points: {evidence.get('rendered_point_count', 'not recorded')}; "
            f"sampling: {evidence.get('sampling_method', 'not recorded')}",
            "Presentation rendering only; the underlying RMSD/RMSF values are unchanged.",
        ]))
    cover_title = 'AutoGMX Molecular Dynamics Analysis Report'
    cover_subtitle = '自动图表、真实数值统计与审慎科学解读'
    footer = 'See the Markdown/HTML report for complete Chinese interpretation and tables.'
    font_path = _pdf_font_for_text([
        cover_title, cover_subtitle, '\n'.join(cover_lines), footer,
        *sections_by_row, *thesis_texts,
    ])
    if font_path is None:
        return '缺少覆盖报告所需字形的字体，PDF 报告未生成'
    font = FontProperties(fname=font_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f'.{report_path.name}.', suffix='.tmp', dir=report_path.parent,
    )
    os.close(descriptor)
    try:
      with matplotlib.rc_context({'pdf.fonttype': 42, 'savefig.bbox': 'tight'}):
       with PdfPages(temporary) as pdf:
        cover = plt.figure(figsize=(8.27, 11.69))
        cover.canvas.draw()
        cover_renderer = cover.canvas.get_renderer()
        cover_font = font.copy()
        cover_font.set_size(10)
        cover_size = cover.get_window_extent(cover_renderer)
        cover_wrapped = _pdf_wrap_lines(
            '\n'.join(cover_lines), cover_renderer, cover_font,
            cover_size.width * .84,
        )
        cover_line_height = cover.dpi * 10 * 1.55 / 72
        cover_capacity = max(1, int(cover_size.height * (.79 - .15) /
                                    cover_line_height))
        for offset in range(0, len(cover_wrapped), cover_capacity):
            if offset:
                plt.close(cover)
                cover = plt.figure(figsize=(8.27, 11.69))
            cover.text(0.08, 0.91, cover_title, fontsize=20, weight="bold",
                       color="#0b5960", fontproperties=font)
            cover.text(0.08, 0.865, cover_subtitle, fontsize=13,
                       fontproperties=font)
            cover.text(0.08, 0.79,
                       '\n'.join(cover_wrapped[offset:offset + cover_capacity]),
                       fontsize=10, va="top", linespacing=1.55,
                       fontproperties=font)
            cover.text(0.08, 0.08, footer, fontsize=9, color="#56636b",
                       fontproperties=font)
            pdf.savefig(cover)
        plt.close(cover)
        for index, analysis in enumerate(analyses):
            record = records[index] if index < len(records) else {}
            png = next(
                (Path(str(item)) for item in record.get("files", [])
                 if str(item).lower().endswith(".png") and Path(str(item)).is_file()),
                None,
            )
            remaining = sections_by_row[index]
            first_page = True
            while True:
                page = plt.figure(figsize=(8.27, 11.69))
                if first_page and png is not None:
                    grid = page.add_gridspec(2, 1, height_ratios=[1.3, 1.7], hspace=0.16)
                    axis = page.add_subplot(grid[0])
                    try:
                        axis.imshow(mpimg.imread(png))
                    except Exception:
                        axis.text(0.5, 0.5, f"Unable to render {png.name}",
                                  ha="center", fontproperties=font)
                    axis.axis('off')
                    text_axis = page.add_subplot(grid[1])
                else:
                    text_axis = page.add_subplot(111)
                text_axis.axis('off')
                page.canvas.draw()
                renderer = page.canvas.get_renderer()
                bounds = text_axis.get_window_extent(renderer)
                body_font = font.copy()
                body_font.set_size(9)
                wrapped = _pdf_wrap_lines(remaining, renderer, body_font, bounds.width * .94)
                line_height = page.dpi * 9 * 1.45 / 72
                capacity = max(1, int(bounds.height * .90 / line_height))
                shown, overflow = wrapped[:capacity], wrapped[capacity:]
                text_axis.text(0.02, 0.98, '\n'.join(shown), va='top', fontsize=9,
                               linespacing=1.45, fontproperties=font)
                pdf.savefig(page)
                plt.close(page)
                if not overflow:
                    break
                remaining = '\n'.join(overflow)
                first_page = False
        for plot, description in zip(thesis_plots, thesis_texts):
            png = Path(str(plot['png']))
            page = plt.figure(figsize=(8.27, 11.69))
            grid = page.add_gridspec(2, 1, height_ratios=[2.5, 0.7], hspace=0.12)
            axis = page.add_subplot(grid[0])
            try:
                axis.imshow(mpimg.imread(png))
            except Exception:
                axis.text(0.5, 0.5, f"Unable to render {png.name}",
                          ha="center", fontproperties=font)
            axis.axis("off")
            text_axis = page.add_subplot(grid[1])
            text_axis.axis("off")
            text_axis.text(0.02, 0.98, description, va="top", fontsize=10,
                           linespacing=1.5, fontproperties=font)
            pdf.savefig(page)
            plt.close(page)
      with open(temporary, 'r+b') as stream:
          os.fsync(stream.fileno())
      # Commit only after PdfPages has closed successfully.  A failed render
      # therefore leaves an existing report PDF byte-identical.
      _replace_with_retry(temporary, report_path)
    finally:
      Path(temporary).unlink(missing_ok=True)
    return None


def generate_scientific_report(
    output_root: Path,
    inputs: Mapping[str, Any],
    selected: Sequence[str],
    standard: Mapping[str, Any],
    figure_records: Sequence[Mapping[str, Any]],
    *,
    basins: Mapping[str, Any] | None = None,
    language: str = "zh",
    big_thesis: Mapping[str, Any] | None = None,
    result_snapshot: FrozenAnalysisResultRegistry | None = None,
) -> dict[str, Any]:
    """Generate traceable Markdown/HTML/PDF reports and machine-readable tables."""
    output_root = Path(output_root)
    report_dir = output_root / "report"
    table_dir = output_root / "tables"
    report_dir.mkdir(parents=True, exist_ok=True)
    table_dir.mkdir(parents=True, exist_ok=True)
    legacy_warning = None
    if result_snapshot is None:
        loaded = load_snapshot_or_legacy(output_root)
        if loaded.snapshot is None:
            raise ValueError(f'Cannot render invalid result publication: {loaded.failure}')
        result_snapshot = loaded.snapshot
        if loaded.status is AnalysisStatus.LEGACY_UNVERIFIED:
            legacy_warning = LEGACY_REPORT_WARNING
    if not isinstance(result_snapshot, FrozenAnalysisResultRegistry):
        raise TypeError('result_snapshot must be FrozenAnalysisResultRegistry')
    if any(r.status is AnalysisStatus.LEGACY_UNVERIFIED for r in result_snapshot.results):
        legacy_warning = LEGACY_REPORT_WARNING
    if big_thesis is None or result_snapshot.run_id is not None:
        # The caller is the source of truth for whether this optional stage was
        # requested.  Do not revive a manifest left by an older run in a reused
        # output directory.
        big_thesis_report = {
            "status": "not_requested",
            "plot_count": 0,
            "plots": [],
            "manifest": None,
            "directory": None,
            "failed_outputs": [],
            "warnings": [],
        }
        if big_thesis is not None:
            big_thesis_report['status'] = 'blocked'
            big_thesis_report['warnings'] = [
                '大论文图展示清单尚未纳入冻结结果；本报告不读取外部清单数值。'
            ]
    else:
        big_thesis_report = collect_big_thesis_report(output_root, big_thesis)
        # Legacy pictures may be browsed, but unaudited point counts and
        # sampling claims must not be presented as verified numerical evidence.
        for plot in big_thesis_report.get('plots', []):
            plot['evidence'] = {}
        big_thesis_report['warnings'].append(LEGACY_REPORT_WARNING)
    # Keep only caller-supplied descriptive input identity. MDP/log parsing,
    # including duration arithmetic and LINCS counts, belongs to producers.
    summary = {
        'topology_tpr': inputs.get('topology') or '未找到',
        'trajectory': inputs.get('trajectory') or '未找到',
        'energy_edr': inputs.get('energy') or '未找到',
        'coordinates': inputs.get('coordinates') or '未找到',
        'ligands': ', '.join(inputs.get('ligand_resnames', [])) or '未识别',
    }
    _write_dict_table(
        summary,
        table_dir / "simulation_summary.csv",
        table_dir / "simulation_summary.md",
    )

    sampling = {}  # Per-result sampling below comes exclusively from the snapshot.
    if not isinstance(sampling, Mapping):
        sampling = {}
    figure_records, analyses, rendered = _snapshot_report_rows(result_snapshot, figure_records, output_root)
    frozen_summary = _frozen_summary_evidence(result_snapshot)
    frozen_pca_diagnostics = frozen_summary.get("pca_diagnostics")
    frozen_trajectory_capability = frozen_summary.get("trajectory_capability")
    frozen_frame_sources = frozen_summary.get("frame_sources") or []
    frozen_evidence_reason = str(frozen_summary.get("reason") or "")
    stats_path = table_dir / "figure_statistics.csv"
    handle = io.StringIO(newline="")
    fieldnames = [
        'result_key', 'status', 'warnings', 'reason', 'statistics', 'sampling',
        "figure", "kind", "statistical_basis", "n_points",
        "value", "temporal_semantics",
        "object_a", "object_a_component_id", "object_b", "object_b_component_id",
        "atom_selection", "time_range", "x_unit", "y_unit", "question",
        "mean", "median", "std", "iqr", "min", "max",
        "ci95_low", "ci95_high", "autocorrelation_frames", "effective_samples",
        "stability_status", "plateau_start",
    ]
    writer = csv.DictWriter(handle, fieldnames=fieldnames)
    writer.writeheader()
    for analysis in analyses:
        stats = analysis.get("stats") or {}
        stability = analysis.get("stability") or {}
        metadata = _mapping(analysis.get("figure_metadata"))
        object_a = _mapping(metadata.get("object_a"))
        object_b = _mapping(metadata.get("object_b"))
        units = _mapping(metadata.get("units"))
        basis = str(analysis.get("statistical_basis") or "unavailable")
        time_fields = {
            key: stats.get(key, "")
            for key in (
                "ci95_low", "ci95_high", "autocorrelation_frames",
                "effective_samples",
            )
        } if basis == "time_series" else {
            "ci95_low": "", "ci95_high": "",
            "autocorrelation_frames": "", "effective_samples": "",
        }
        writer.writerow({
            'result_key': analysis['result_key'], 'status': analysis['status'],
            'warnings': analysis['warnings'], 'reason': analysis['reason'],
            'statistics': json.dumps(analysis['rendered_statistics'], ensure_ascii=False),
            'sampling': json.dumps(analysis['sampling'], ensure_ascii=False),
            "figure": analysis["title"],
            "kind": analysis["kind"],
            "statistical_basis": basis,
            "n_points": stats.get("n_points", stats.get("n_frames", "")),
            "value": (stats.get("value", stats.get("mean", ""))
                      if basis == "snapshot" else stats.get("value", "")),
            "temporal_semantics": stats.get("temporal_semantics", ""),
            "object_a": object_a.get("name", ""),
            "object_a_component_id": object_a.get("component_id", ""),
            "object_b": object_b.get("name", ""),
            "object_b_component_id": object_b.get("component_id", ""),
            "atom_selection": _format_selections(_mapping(metadata.get("selections"))),
            "time_range": _mapping(metadata.get("time_range")).get("display", "")
            if basis == "time_series" else "",
            "x_unit": units.get("x", ""),
            "y_unit": analysis.get('ordinate_unit', units.get("y", "")),
            "question": metadata.get("question", ""),
            **{
                key: stats.get(key, "") if basis != "snapshot" else ""
                for key in ("mean", "median", "std", "iqr", "min", "max")
            },
            **time_fields,
            "stability_status": stability.get("status", ""),
            "plateau_start": stability.get("plateau_start", ""),
        })
    atomic_write_bytes(stats_path, handle.getvalue().encode("utf-8-sig"))

    # Summary prose follows each row's temporal guard; raw warnings stay in
    # the frozen snapshot and render trace. Repeated source rows share warnings.
    warnings = list(dict.fromkeys(
        _compact_warning(item['warnings']) for item in analyses if item['warnings']
    ))
    capabilities = [{
        'analysis': item['result_key'], 'status': item['status'],
        'missing_or_reason': item['reason'] or item['warnings'],
        'how_to_fix': (
            '' if result_snapshot.get(item['result_key']).allows_scientific_interpretation else
            '选择至少两帧的 MD 轨迹区间' if item['status'] == AnalysisStatus.NOT_APPLICABLE.value else
            '重新运行分析并验证来源'
        ),
        'impact': '' if result_snapshot.get(item['result_key']).allows_scientific_interpretation else '不作正常科学解释',
    } for item in analyses]
    capabilities.extend(row for row in _capability_rows(inputs, [], [], [], [])
                        if row['status'] in {'跳过', '未自动执行'})
    capability_path = table_dir / "analysis_capabilities.csv"
    handle = io.StringIO(newline="")
    writer = csv.DictWriter(
        handle, fieldnames=["analysis", "status", "missing_or_reason", "how_to_fix", "impact"]
    )
    writer.writeheader()
    writer.writerows(capabilities)
    atomic_write_bytes(capability_path, handle.getvalue().encode("utf-8-sig"))

    lines = [
        "# AutoGMX 分子动力学结果分析报告", "",
        "> 本报告只解释冻结结果中的可核验计算。缺失分析会明确列出，不以模板伪造数据。", "",
        "## 1. 执行摘要", "",
        f"- 选择的分析模式包含：{', '.join(selected) if selected else '未记录'}",
        f"- 可解释冻结结果：{sum(r.allows_scientific_interpretation for r in result_snapshot.results)}",
        f"- 图表记录：{len(figure_records)}",
        f"- 自动警告：{len(warnings)}",
        "- 只有横轴明确为时间的逐帧序列才估计自相关时间、有效样本数和平台；"
        "RMSF 位置、PCA 模态、聚类编号及矩阵单元不套用逐帧统计。",
        "- 自相关修正区间仍不是独立重复；体系间比较应优先使用独立重复轨迹作为统计单位。",
        "", "## 2. 模拟体系与参数", "",
        "[模拟摘要表](../tables/simulation_summary.md)", "",
        "## 3. 完整性与可分析能力", "",
        "| 分析 | 状态 | 缺失/原因 | 如何补充 | 对其他分析的影响 |",
        "|---|---|---|---|---|",
    ]
    identity_lines = [f'- {name}: `{getattr(result_snapshot, name)}`'
                      for name in ('run_id', 'execution_id', 'result_set_digest')]
    lines[2:2] = ([f'> {legacy_warning}', ''] if legacy_warning else []) + identity_lines + ['']
    if standard.get("multimer_mode") is True:
        multimer_lines = [
            "- 多聚体模式：整个多聚体 RMSD 同时反映各亚基的内部构象变化"
            "与亚基间相对运动（三级＋四级结构变化）。",
            "- 逐链自身拟合 RMSD 主要描述该蛋白链的内部构象稳定性，"
            "不会保留亚基整体平移或旋转。",
            "- 整个多聚体 RMSD 较高不能单独证明二聚体解离；"
            "必须结合链间距离、接触数和界面氢键等证据。",
            "",
        ]
        section_index = next(
            (
                index for index, line in enumerate(lines)
                if str(line).startswith("## 2.")
            ),
            len(lines),
        )
        lines[section_index:section_index] = multimer_lines
    pca_diagnostics = _mapping(frozen_pca_diagnostics)
    heuristic_lines = _pca_confidence_report_lines(pca_diagnostics)
    if heuristic_lines:
        pca_statuses = set(frozen_summary.get("pca_result_statuses") or ())
        if pca_statuses & {AnalysisStatus.INVALID.value, AnalysisStatus.SUSPECT.value,
                           AnalysisStatus.BLOCKED.value}:
            heuristic_lines = [
                "- 冻结 PCA 失败/可疑诊断（仅供排查，不作正常科学结论）。",
                *heuristic_lines,
            ]
        heuristic_lines = [
            "- 冻结 PCA 结果关联/状态：" + "; ".join(
                f"{item['result_key']} / {item['status']}" for item in frozen_summary["pca_associations"]),
            "- PCA 诊断用途：" + frozen_summary["pca_usage"],
            *heuristic_lines,
        ]
        pca_reason = _summary_component_reason(frozen_summary, "pca_diagnostics")
        if pca_reason:
            heuristic_lines.append(f"- 部分结果冻结 PCA 诊断：未知/未记录；原因：{pca_reason}。")
        section_index = next(
            (index for index, line in enumerate(lines) if str(line).startswith("## 2.")),
            len(lines),
        )
        lines[section_index:section_index] = [
            "## PCA convergence diagnostics", "", *heuristic_lines, "",
        ]
    elif frozen_evidence_reason or selected:
        section_index = next((index for index, line in enumerate(lines) if str(line).startswith("## 2.")), len(lines))
        lines[section_index:section_index] = [
            "## PCA convergence diagnostics", "",
            f"- 冻结 PCA 诊断：未知/未记录；原因：{_summary_component_reason(frozen_summary, 'pca_diagnostics') or frozen_evidence_reason or '冻结证据不可用'}。", "",
        ]
    if sampling:
        stride = max(1, int(sampling.get("frame_stride", 1) or 1))
        original = sampling.get("original_total_frames", sampling.get("original_frames"))
        # Planned/preflight counts are intentionally excluded from scientific
        # report projection; only materialized reader evidence is eligible.
        selected_interval = None
        analyzed = None
        actual = sampling.get("actual_sampling") if isinstance(sampling.get("actual_sampling"), Mapping) else {}
        heavy = sampling.get("heavy_analyses") if isinstance(sampling.get("heavy_analyses"), Mapping) else {}
        actual_count = actual.get("frame_count", actual.get("actual_frame_count"))
        actual_first = actual.get("actual_first_timestamp_ps")
        actual_last = actual.get("actual_last_timestamp_ps")
        start_ps = sampling.get("start_ps")
        end_ps = sampling.get("end_ps")
        sampling_lines = [
            "- 分析抽帧计划：所选区间先完整重建 PBC 并拟合，之后才对重型分析轨迹抽帧。",
            f"- 轨迹总帧数：{original if original is not None else '无法预读'}。",
            f"- 所选时间范围内帧数："
            f"{selected_interval if selected_interval is not None else '无法预读'}。",
            f"- 实际请求时间范围："
            f"{start_ps if start_ps is not None else '轨迹首帧'}–"
            f"{end_ps if end_ps is not None else '轨迹末帧'} ps。",
            f"- 重型分析计划步长：每 {stride} 帧取 1 帧；预计重型分析 "
            f"{analyzed if analyzed is not None else '未知'} 帧。",
            f"- PBC 重建后实际读取帧数：{actual_count if actual_count is not None else '未能读取'}；"
            f"实际时间轴：{actual_first if actual_first is not None else '未知'}–"
            f"{actual_last if actual_last is not None else '未知'} ps；"
            f"状态：{actual.get('time_axis_status', actual.get('status', '未记录'))}。",
        ]
        if heavy:
            heavy_actual = heavy.get("actual_sampling") if isinstance(heavy.get("actual_sampling"), Mapping) else {}
            sampling_lines.append(
                f"- 重型分析实际帧数：{heavy_actual.get('frame_count', '未测得')}；"
                f"策略：{heavy.get('sampling_policy', heavy.get('sampling_mode', '未记录'))}。"
            )
        if stride > 1:
            sampling_lines.append(
                "- 抽帧可降低长轨迹后处理耗时，但可能漏掉寿命短于采样间隔的"
                "瞬态事件；最终精细复核可把最大分析帧数设为 0（全部帧）。"
            )
        else:
            sampling_lines.append("- 所选区间未进行额外抽帧。")
        if sampling.get("warning"):
            sampling_lines.append(f"- 采样警告：{sampling['warning']}")
        sampling_lines.append("")
        section_index = next(
            (
                index for index, line in enumerate(lines)
                if str(line).startswith("## 2.")
            ),
            len(lines),
        )
        lines[section_index:section_index] = sampling_lines
    for row in capabilities:
        lines.append(
            "| {analysis} | {status} | {missing_or_reason} | {how_to_fix} | {impact} |".format(
                **{key: str(value).replace("|", "/") for key, value in row.items()}
            )
        )
    trajectory_capability = frozen_trajectory_capability
    if isinstance(trajectory_capability, Mapping):
        lines.extend(["", "### 轨迹能力", ""])
        selected_count = trajectory_capability.get("selected_frame_count")
        lines.append(f"- 所选区间实际帧数：{selected_count if selected_count is not None else '未能确定'}。")
        if trajectory_capability.get("is_single_frame"):
            lines.append("- STATIC_SNAPSHOT_ONLY：这是一个静态构象，不是正常 MD 时间序列；动态统计不可用。")
        capabilities_map = trajectory_capability.get("capabilities")
        if isinstance(capabilities_map, Mapping):
            for name, item in capabilities_map.items():
                if isinstance(item, Mapping):
                    lines.append(
                        f"- {name}：{item.get('status')}；帧数 "
                        f"{item.get('frame_count', '未知')}；原因 {item.get('reason') or '无'}。"
                    )
        capability_reason = _summary_component_reason(frozen_summary, "trajectory_capability")
        if capability_reason:
            lines.append(f"- 部分结果轨迹能力：未知/未记录；原因：{capability_reason}。")
    else:
        lines.extend(["", "### 轨迹能力", "",
                      f"- 所选区间实际帧数：未知/未记录；原因：{_summary_component_reason(frozen_summary, 'trajectory_capability') or frozen_evidence_reason or '冻结证据不可用'}。"])
    if warnings:
        lines.extend(["", "### 运行警告", ""])
        lines.extend(f"- {warning}" for warning in warnings)
        log_candidates = [
            output_root / "logs" / "commands.log",
            output_root.parent / "logs" / "commands.log",
            output_root / "analysis" / "logs" / "commands.log",
        ]
        command_log = next((path for path in log_candidates if path.is_file()), None)
        if command_log is not None:
            log_relative = Path(
                os.path.relpath(command_log, report_dir)
            ).as_posix()
            lines.append(
                f"- 完整命令输出与原始错误保留在 [commands.log]({log_relative})；"
                "上方仅显示对象名和简明错误摘要。"
            )

    # Every report format below consumes this one frozen projection.
    frame_sources = [_json_safe_report_value(dict(row)) for row in frozen_frame_sources]
    frame_sources_path = table_dir / "analysis_frame_sources.json"
    atomic_write_json(frame_sources_path, {
        "schema_version": 1, "available": bool(frame_sources),
        "run_id": result_snapshot.run_id,
        "execution_id": result_snapshot.execution_id,
        "result_set_digest": result_snapshot.result_set_digest,
        "reason": (_summary_component_reason(frozen_summary, "frame_sources")
                   or ("" if frame_sources else (frozen_evidence_reason or "冻结证据不可用"))),
        "component_reasons": frozen_summary["component_reasons"]["frame_sources"],
        "frame_sources": frame_sources,
    })
    summary_evidence_path = table_dir / "analysis_summary_evidence.csv"
    summary_rows = []
    if isinstance(frozen_pca_diagnostics, Mapping):
        summary_rows.append({
            "section": "pca_diagnostics",
            "result_keys": ";".join(frozen_summary.get("pca_result_keys") or ()),
            "result_statuses": ";".join(frozen_summary.get("pca_result_statuses") or ()),
            "usage": frozen_summary["pca_usage"],
            "value": json.dumps(frozen_pca_diagnostics, ensure_ascii=False, sort_keys=True),
            "reason": "",
        })
    if isinstance(frozen_trajectory_capability, Mapping):
        summary_rows.append({
            "section": "trajectory_capability",
            "result_keys": ";".join(frozen_summary.get("result_keys") or ()),
            "value": json.dumps(frozen_trajectory_capability, ensure_ascii=False, sort_keys=True),
            "reason": "",
        })
    summary_rows.extend({
        "section": "frame_source", "result_keys": str(row.get("result_key") or ""),
        "value": json.dumps(row, ensure_ascii=False, sort_keys=True), "reason": "",
    } for row in frame_sources)
    for component, entries in frozen_summary["component_reasons"].items():
        summary_rows.extend({
            "section": component, "result_keys": entry["result_key"],
            "value": "", "reason": entry["reason"], "usage": "unknown/not recorded",
        } for entry in entries)
    if not summary_rows:
        summary_rows.append({
            "section": "unavailable", "result_keys": "", "value": "",
            "reason": frozen_evidence_reason or "frozen_report_evidence_unavailable",
        })
    summary_handle = io.StringIO(newline="")
    summary_writer = csv.DictWriter(
        summary_handle,
        fieldnames=("run_id", "execution_id", "result_set_digest", "section",
                    "result_keys", "result_statuses", "usage", "value", "reason"),
    )
    summary_writer.writeheader()
    for row in summary_rows:
        summary_writer.writerow({
            "run_id": result_snapshot.run_id,
            "execution_id": result_snapshot.execution_id,
            "result_set_digest": result_snapshot.result_set_digest,
            **row,
        })
    atomic_write_bytes(summary_evidence_path, summary_handle.getvalue().encode("utf-8-sig"))
    if frame_sources:
        lines.extend([
            "", "### 指标实际轨迹来源", "",
            "以下帧数仅来自已读取的物化轨迹证据；未测得时不以计划值替代。"
            "PCA、聚类、DCCM 与 FEL 派生结果使用重型轨迹；mdmat 保持 Geometry 轨迹。", "",
            "| 指标 | 对象 | 轨迹角色 | 实际帧数 | 采样策略 | 轨迹文件 |",
            "|---|---|---|---:|---|---|",
        ])
        for row in frame_sources:
            def cell(value: Any) -> str:
                return str(value if value is not None else "未测得").replace("|", "/").replace("\n", " ")

            lines.append(
                "| " + " | ".join(cell(value) for value in (
                    "mdmat" if row.get("analysis") == "residue_contact_matrix" else row.get("analysis"),
                    row.get("target"), row.get("trajectory_role"),
                    row.get("actual_frame_count"), row.get("sampling_policy"),
                    row.get("trajectory_path"),
                )) + " |"
            )
        lines.append("")

    source_reason = _summary_component_reason(frozen_summary, "frame_sources")
    if source_reason:
        lines.extend(["", "### 指标实际轨迹来源证据缺失", "",
                      f"- 受影响的指标实际帧数：未知/未记录；原因：{source_reason}。", ""])

    lines.extend(["", "## 4. 图文结果", ""])
    for index, (record, analysis) in enumerate(zip(figure_records, analyses), start=1):
        png = next(
            (Path(str(item)) for item in record.get("files", [])
             if str(item).lower().endswith(".png") and Path(str(item)).is_file()),
            None,
        )
        stats = analysis.get("stats") or {}
        stability = analysis.get("stability") or {}
        basis = str(analysis.get("statistical_basis") or "unavailable")
        metadata = _mapping(analysis.get("figure_metadata"))
        object_a = _mapping(metadata.get("object_a"))
        object_b = _mapping(metadata.get("object_b"))
        lines.extend([
            f"### 图{index}：{analysis['title']}", "",
            f"- result_key: `{analysis['result_key']}`",
            f"- 状态: {analysis['status']}",
            f"- 冻结来源: `{analysis.get('source') or '结果整体'}`", "",
            "**图注：**", analysis["caption"], "",
            "**关键结果：**",
            f"- 对象A：{object_a.get('name', '未记录')}（组件ID "
            f"{object_a.get('component_id', '未记录')}；组 "
            f"{object_a.get('selection', '未记录')}）",
            (
                f"- 对象B：{object_b.get('name')}（组件ID "
                f"{object_b.get('component_id', '未记录')}；组 "
                f"{object_b.get('selection', '未记录')}）"
                if object_b else "- 对象B：不适用（单对象分析）"
            ),
            f"- 本图回答：{metadata.get('question', '旧版元数据未记录')}",
        ])
        if png is not None:
            relative = Path(os.path.relpath(png, report_dir)).as_posix()
            lines.extend(["", f"![{analysis['title']}]({relative})"])
        if analysis['warnings']:
            lines.append(f"- 警告：{analysis['warnings']}")
        if analysis['reason']:
            lines.append(f"- 原因：{analysis['reason']}")
        animation_raw = str(record.get("animation") or "")
        animation_path = Path(animation_raw) if animation_raw else None
        if animation_path is not None and animation_path.is_file():
            animation_relative = Path(
                os.path.relpath(animation_path, report_dir)
            ).as_posix()
            lines.insert(
                len(lines) - 1,
                f"[播放或下载完整轨迹 MP4]({animation_relative})",
            )
            lines.insert(len(lines) - 1, "")
        if stats and basis == "time_series":
            for key, label in (("mean", "均值"), ("median", "中位数"),
                               ("std", "标准差"), ("iqr", "四分位距"),
                               ("min", "最小值"), ("max", "最大值"),
                               ("ci95_low", "95% CI 下限"),
                               ("ci95_high", "95% CI 上限"),
                               ("effective_samples", "有效样本数估计")):
                if key in stats:
                    lines.append(f"- {label}：{_format(stats[key])}")
        elif stats and basis == "snapshot":
            lines.extend([
                f"- 单帧数值：{_format(stats.get('value', stats.get('mean')))}",
                "- n=1；模式=SNAPSHOT；时间统计、SD、趋势与稳定性判断不适用。",
            ])
        elif stats and basis == "residue_or_atom_positions":
            lines.extend([
                f"- 报告位置数：{int(stats.get('n_points', stats.get('n_frames', 0)))}",
                f"- 中位数与四分位距：{_format(stats.get('median'))}；"
                f"{_format(stats.get('q1'))}–{_format(stats.get('q3'))}",
                f"- 最小值–最大值：{_format(stats.get('min'))}–{_format(stats.get('max'))}",
                "- 位置之间不是独立时间帧，本图不报告自相关修正置信区间。",
            ])
        elif stats and basis == "eigenmodes":
            lines.extend([
                f"- 模态数：{int(stats.get('n_points', stats.get('n_frames', 0)))}",
                f"- 特征值范围：{_format(stats.get('min'))}–{_format(stats.get('max'))}",
                "- 横轴为特征向量序号，不报告有效独立帧数或平台。",
            ])
        elif stats and basis == "clusters":
            lines.extend([
                f"- 簇数：{int(stats.get('n_points', stats.get('n_frames', 0)))}",
                f"- 簇大小范围：{_format(stats.get('min'))}–{_format(stats.get('max'))}",
                "- 横轴为簇编号，不报告有效独立帧数或时间漂移。",
            ])
        elif stats and basis in {"sampled_conformations", "sampled_probability_surface"}:
            lines.extend([
                f"- 已采样构象点数：{int(stats.get('n_points', stats.get('n_frames', 0)))}",
                "- 坐标覆盖与盆地数值见下方结果分析；不把坐标点当独立重复。",
            ])
        elif basis == "matrix_cells":
            derived = _mapping(analysis.get("derived_summary"))
            lines.extend([
                f"- 矩阵尺寸：{derived.get('rows', derived.get('residues', '未知'))}×"
                f"{derived.get('columns', derived.get('residues', '未知'))}",
                f"- 数值范围：{_format(derived.get('minimum', derived.get('max_anticorrelation')))}–"
                f"{_format(derived.get('maximum', derived.get('max_positive_correlation')))}",
                "- 矩阵单元不是时间帧，不报告有效独立帧数或平台。",
            ])
        elif stats and basis == "histogram_bins":
            lines.extend([
                f"- 分布箱数：{int(stats.get('n_points', stats.get('n_frames', 0)))}",
                "- 分布箱不是时间帧，不报告有效独立帧数或平台。",
            ])
        else:
            for key, label in (("value", "数值"), ("mean", "均值"),
                               ("median", "中位数"), ("min", "最小值"),
                               ("max", "最大值"), ("n_points", "记录点数")):
                if key in stats:
                    lines.append(f"- {label}：{_format(stats[key])}")
        if stability:
            lines.append(
                "- 描述性平台诊断："
                f"{stability.get('interpretation', 'no definitive plateau/convergence claim')}"
            )
            if stability.get("plateau_start") is not None:
                lines.append(
                    f"- 相对平台起点：约 {stability['plateau_start']:.4g} "
                    f"{stability.get('time_unit', '')}"
                )
            lines.append(f"- 判定算法：{stability.get('method', '未执行')}")
        lines.extend([
            "", "**结果分析：**", analysis["analysis"],
            "", "**科学意义：**", analysis["meaning"],
            "", "**需要结合的结果：**", analysis["related"],
            "", "**注意事项：**", analysis["caution"], "",
        ])
        if analysis.get('validation_diagnostic'):
            lines.extend(["**冻结验证诊断（仅供排查）：**",
                          analysis['validation_diagnostic'], "",
                          "[完整冻结验证记录](report_manifest.json)；JSON pointer：`"
                          + analysis['validation_reference'].split('#', 1)[1] + "`。", ""])
        if analysis['evidence_text']:
            lines.extend(["<details><summary>冻结原始统计 JSON</summary>", "",
                          f"`{analysis['evidence_text']}`", "", "</details>", ""])

    has_big_thesis_section = big_thesis_report.get("status") != "not_requested"
    if has_big_thesis_section:
        status = str(big_thesis_report.get("status", "failed"))
        plot_count = int(big_thesis_report.get("plot_count", 0) or 0)
        lines.extend([
            "", "## 5. 大论文图", "",
            f"- 生成状态：`{status}`",
            f"- 已验证 PNG 图数：{plot_count}",
            "- 展示图不构成额外科学证据；数值与采样信息以冻结结果为准。",
        ])
        manifest_raw = str(big_thesis_report.get("manifest") or "")
        if manifest_raw and Path(manifest_raw).is_file():
            manifest_relative = Path(
                os.path.relpath(Path(manifest_raw), report_dir)
            ).as_posix()
            lines.append(f"- [打开大论文图清单]({manifest_relative})")
        lines.append("")
        for index, plot_raw in enumerate(big_thesis_report.get("plots", []), start=1):
            plot = _mapping(plot_raw)
            png = Path(str(plot.get("png", "")))
            if not png.is_file():
                continue
            relative_png = Path(os.path.relpath(png, report_dir)).as_posix()
            metric = str(plot.get("metric", "未知")).upper()
            unit = str(plot.get("unit", "未知"))
            evidence = _mapping(plot.get("evidence"))
            lines.extend([
                f"### 大论文图{index}：{plot.get('title', png.stem)}", "",
                f"![{plot.get('title', png.stem)}]({relative_png})", "",
                f"- 类型：{metric}；单位：{unit}",
                f"- 取点证据：源点数 {evidence.get('source_point_count', '未记录')}；"
                f"实际绘制点数 {evidence.get('rendered_point_count', '未记录')}；"
                f"方法 {evidence.get('sampling_method', '未记录')}",
            ])
            format_links: list[str] = []
            for format_name in ("pdf", "svg", "tiff"):
                path_raw = _mapping(plot.get("formats")).get(format_name)
                path = Path(str(path_raw or ""))
                if not path.is_file():
                    continue
                relative = Path(os.path.relpath(path, report_dir)).as_posix()
                format_links.append(f"[{format_name.upper()}]({relative})")
            if format_links:
                lines.append("- 其他格式：" + " / ".join(format_links))
            lines.append("")
        failures = [
            item for item in big_thesis_report.get("failed_outputs", [])
            if isinstance(item, Mapping)
        ]
        if failures:
            lines.extend(["### 未成功生成的格式", ""])
            for item in failures:
                failed_name = Path(str(item.get("path", "未知文件"))).name
                lines.append(f"- {failed_name}：{item.get('error', '未记录原因')}")
            lines.append("")
        for warning in big_thesis_report.get("warnings", []):
            lines.append(f"- 大论文图警告：{warning}")

    section_shift = 1 if has_big_thesis_section else 0
    # Refer to the canonical result section; never revive the caller's basin
    # dictionary or claim that a recorded frozen basin result is missing.
    basin_results = [result for result in result_snapshot.results
                     if result.analysis_id == 'free_energy_basins']
    lines.extend(["", f"## {5 + section_shift}. 构象盆地与代表结构", ""])
    if basin_results:
        lines.extend(f'- `{result.key}`：{result.status.value}；统计与限制见上方冻结结果。'
                     for result in basin_results)
    else:
        lines.append("未得到可报告的自由能盆地；不会用最后一帧冒充代表结构。")
        if basins:
            lines.append("源文件未提供时间列；代表帧时间保持未验证，不显示伪造时间值。")
    convergence_lines = (
        ["- 当前仅有单帧静态构象；没有时间变化证据，不判断平衡、稳定性或收敛。"]
        if isinstance(trajectory_capability, Mapping) and trajectory_capability.get("is_single_frame")
        else [
            "- “相对稳定”由滑动窗口斜率、窗口均值变化和方差变化联合判断。",
            "- 该判断描述轨迹内部行为，不等同热力学完全收敛。",
            "- 若无独立重复，无法把逐帧波动当作体系间生物学重复。",
        ]
    )
    lines.extend([
        "", f"## {6 + section_shift}. 收敛性总结", "",
        *convergence_lines,
        "", f"## {7 + section_shift}. 主要局限性", "",
        "- 经典 MD 的几何变化不能证明发生化学反应。",
        "- 单条轨迹中的偶然事件不能自动推广为普遍机制。",
        "- RMSD 平台、高 RMSF、低 Rg 或较大接触数均不能单独证明稳定性或活性。",
        "- MM/PBSA、口袋/通道、增强采样或 QM/MM 数据缺失时，本报告不会给出对应数值。",
        "- 统计显著性只有在存在足够独立重复并明确检验方法时才可报告。",
        "", f"## {8 + section_shift}. 可复现文件", "",
        "- [模拟摘要 CSV](../tables/simulation_summary.csv)",
        "- [逐图统计 CSV](../tables/figure_statistics.csv)",
        "- [分析能力与缺失项 CSV](../tables/analysis_capabilities.csv)",
        "- 原始 XVG、CSV、图像和命令日志保留在本分析目录中。",
    ])
    if language.lower().startswith("en"):
        lines.insert(2, "> Selected language is English; numerical tables are language-neutral, while the safety interpretation remains bilingual-ready.")

    markdown_path = report_dir / "MD_analysis_report.md"
    markdown_text = "\n".join(lines) + "\n"
    atomic_write_bytes(markdown_path, markdown_text.encode("utf-8"))
    html_path = report_dir / "MD_analysis_report.html"
    atomic_write_bytes(html_path, _markdown_html(markdown_text).encode("utf-8"))
    pdf_path = report_dir / "MD_analysis_report.pdf"
    pdf_warning = _write_pdf(
        pdf_path, figure_records, analyses,
        dict(summary, report_identity={name: getattr(result_snapshot, name)
             for name in ('run_id', 'execution_id', 'result_set_digest')},
             legacy_warning=legacy_warning,
             frozen_summary_evidence=frozen_summary), big_thesis_report
    )
    trace = ReportRenderTrace(1, 'scientific_report', result_snapshot.run_id,
                              result_snapshot.execution_id, result_snapshot.result_set_digest,
                              tuple(rendered)) if result_snapshot.run_id is not None else None
    trace_payload = {
        'schema_version': 1, 'renderer_id': 'scientific_report',
        'run_id': result_snapshot.run_id, 'execution_id': result_snapshot.execution_id,
        'result_set_digest': result_snapshot.result_set_digest,
        'summary_evidence': frozen_summary,
        'rendered_results': [{
            'result_key': item.result_key, 'status': item.status.value,
            'statistics': thaw_json(item.statistics),
            'sampling': item.sampling.to_dict() if item.sampling else None,
            'warnings': [warning.to_dict() for warning in item.warnings],
            'artifact_ids': list(item.artifact_ids),
            'scientific_interpretation': item.scientific_interpretation,
        } for item in (trace.rendered_results if trace else rendered)],
    }
    trace_path = report_dir / 'MD_analysis_report_trace.json'
    atomic_write_json(trace_path, trace_payload)
    payload = {
        'run_id': result_snapshot.run_id, 'execution_id': result_snapshot.execution_id,
        'result_set_digest': result_snapshot.result_set_digest, 'trace': str(trace_path),
        "markdown": str(markdown_path),
        "html": str(html_path),
        "pdf": str(pdf_path) if pdf_warning is None and pdf_path.is_file() else None,
        "simulation_summary": str(table_dir / "simulation_summary.csv"),
        "figure_statistics": str(stats_path),
        "capabilities": str(capability_path),
        "frame_sources": str(frame_sources_path) if frame_sources_path is not None else None,
        "summary_evidence_csv": str(summary_evidence_path),
        "summary_evidence": frozen_summary,
        "figure_analyses": analyses,
        "big_thesis_plots": big_thesis_report,
        "warnings": [item for item in [legacy_warning, pdf_warning] if item],
    }
    manifest = report_dir / "report_manifest.json"
    payload = normalize_runtime_metadata(payload)
    atomic_write_json(manifest, payload)
    payload["manifest"] = str(manifest)
    return payload
