"""Machine-readable and human-readable reports for solution recipe plans."""

from __future__ import annotations

import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .solution_catalog import buffer_record, salt_record, species_record
from .solution_planner import CalculationEvidence, ComponentPlan, SolutionPlan


_STAGE_LIMIT = "此报告仅为第一阶段规划结果，尚未证明多组分拓扑和坐标已构建。"


def _target_payload(component: ComponentPlan) -> dict[str, Any] | None:
    if component.target is None:
        return None
    return {"value": component.target.value, "unit": component.target.unit}


def _evidence_payload(evidence: CalculationEvidence) -> dict[str, Any]:
    return {
        "label": evidence.label,
        "formula": evidence.formula,
        "inputs": {key: value for key, value in evidence.inputs},
        "result": evidence.result,
    }


def _catalog_source(component: ComponentPlan) -> str | None:
    if component.category == "salt":
        record = salt_record(component.species)
    elif component.category == "buffer":
        record = buffer_record(component.species)
    else:
        record = species_record(component.species)
    return None if record is None else record.source


def _component_payload(component: ComponentPlan) -> dict[str, Any]:
    return {
        "id": component.identifier,
        "species": component.species,
        "category": component.category,
        "parent_id": component.parent_id,
        "target": _target_payload(component),
        "recommended_count_raw": component.recommended_count_raw,
        "recommended_count": component.recommended_count,
        "user_override_count": component.user_override_count,
        "override_reason": component.override_reason,
        "final_count": component.final_count,
        "achieved_concentration_M": component.achieved_concentration_M,
        "achieved_composition": component.achieved_composition,
        "charge_e": component.charge_e,
        "parameter_status": component.parameter_status,
        "provenance": component.provenance,
        "catalog_source": _catalog_source(component),
        "status": component.status,
        "calculation_evidence": [_evidence_payload(item) for item in component.evidence],
        "warnings": list(component.warnings),
    }


def solution_plan_payload(plan: SolutionPlan) -> dict[str, Any]:
    """Return a complete JSON-compatible audit payload."""

    return {
        "schema_version": 1,
        "software_version": __version__,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": plan.status,
        "stage_limit": _STAGE_LIMIT,
        "planning": {
            "stage": plan.context.stage,
            "volume_nm3": plan.planning_volume_nm3,
            "volume_source": plan.volume_source,
            "box_volume_nm3": plan.context.box_volume_nm3,
            "effective_solvent_volume_nm3": plan.context.effective_solvent_volume_nm3,
            "temperature_K": plan.context.temperature_K,
            "target_ph": plan.context.target_ph,
            "base_solvent_fraction": plan.base_solvent_fraction,
        },
        "components": [_component_payload(component) for component in plan.components],
        "buffer_distributions": [
            {
                "buffer_id": item.buffer_id,
                "system": item.system,
                "form_identifier": item.form_identifier,
                "fraction": item.fraction,
                "recommended_count_raw": item.recommended_count_raw,
                "final_count": item.final_count,
                "charge_e": item.charge_e,
                "pka_source": item.pka_source,
            }
            for item in plan.buffer_distributions
        ],
        "existing_bulk_deductions": [
            {"species": species_id, "count": count}
            for species_id, count in plan.existing_deductions
        ],
        "preserved_existing_species": [
            {"species": species_id, "role": role, "count": count, "source": source}
            for species_id, role, count, source in plan.preserved_existing
        ],
        "neutralization": [
            {"species": species_id, "count": count}
            for species_id, count in plan.added_counterions
        ],
        "total_charge_e": plan.total_charge_e,
        "ionic_strength_M": plan.ionic_strength_M,
        "warnings": list(plan.warnings),
        "risks": list(plan.risks),
        "errors": list(plan.errors),
        "overrides": [
            {"id": item.identifier, "count": item.count, "reason": item.reason, "confirmed": item.confirmed}
            for item in plan.overrides
        ],
    }


def _value(value: Any, *, digits: int = 6) -> str:
    if value is None:
        return "未解析"
    if isinstance(value, float):
        return f"{value:.{digits}g}"
    return str(value)


def _escape(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_solution_plan_markdown(plan: SolutionPlan) -> str:
    """Render a concise Chinese audit report with all calculation evidence."""

    lines = [
        "# AutoGMX 多组分溶液配方规划报告",
        "",
        f"- 软件版本：{__version__}",
        f"- 计划状态：`{plan.status}`",
        f"- 规划阶段：`{plan.context.stage}`",
        f"- 采用体积：{_value(plan.planning_volume_nm3)} nm³（来源：`{plan.volume_source}`）",
        f"- 温度：{_value(plan.context.temperature_K)} K",
        f"- 最终净电荷：{_value(plan.total_charge_e)} e",
        f"- 实现离子强度：{_value(plan.ionic_strength_M)} M",
        "",
        "## 组分数量",
        "",
        "| ID | 类别 | 物种/体系 | 目标 | 推荐原始值 | 推荐整数 | 覆盖 | 最终数量 | 实现浓度/M | 状态 | 参数状态 | 来源 |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---|---|---|",
    ]
    for component in plan.components:
        target = "—" if component.target is None else f"{component.target.value:g} {component.target.unit}"
        source = _catalog_source(component) or component.provenance
        lines.append(
            "| " + " | ".join((
                _escape(component.identifier),
                _escape(component.category),
                _escape(component.species),
                _escape(target),
                _value(component.recommended_count_raw),
                _value(component.recommended_count),
                _value(component.user_override_count),
                _value(component.final_count),
                _value(component.achieved_concentration_M),
                _escape(component.status),
                _escape(component.parameter_status),
                _escape(source),
            )) + " |"
        )

    lines.extend(("", "## 缓冲形式分布", ""))
    if plan.buffer_distributions:
        lines.extend((
            "| 缓冲体系 | 形式 | 理论分数 | 原始数量 | 最终数量 | 电荷/e | pKa 来源 |",
            "|---|---|---:|---:|---:|---:|---|",
        ))
        for item in plan.buffer_distributions:
            lines.append(
                f"| {_escape(item.system)} | {_escape(item.form_identifier)} | {_value(item.fraction)} | "
                f"{_value(item.recommended_count_raw)} | {_value(item.final_count)} | {_value(item.charge_e)} | {_escape(item.pka_source)} |"
            )
    else:
        lines.append("未配置显式缓冲体系。")

    lines.extend(("", "## 已有离子、保留组分与中和", ""))
    if plan.existing_deductions:
        lines.append("- 已有 bulk 离子扣除：" + "；".join(f"{species}={count}" for species, count in plan.existing_deductions))
    else:
        lines.append("- 已有 bulk 离子扣除：无")
    if plan.preserved_existing:
        lines.append("- 不参与扣除的结构/催化/未知角色：" + "；".join(
            f"{species}({role})={count}，来源={source}"
            for species, role, count, source in plan.preserved_existing
        ))
    else:
        lines.append("- 不参与扣除的结构/催化/未知角色：无")
    if plan.added_counterions:
        lines.append("- 新增中和离子：" + "；".join(f"{species}={count}" for species, count in plan.added_counterions))
    else:
        lines.append("- 新增中和离子：无")

    lines.extend(("", "## 计算公式与证据", ""))
    evidence_found = False
    for component in plan.components:
        for evidence in component.evidence:
            evidence_found = True
            inputs = ", ".join(f"{key}={_value(value)}" for key, value in evidence.inputs)
            lines.append(
                f"- `{component.identifier}` / `{evidence.label}`：`{evidence.formula}`；"
                f"输入 {inputs}；结果 {_value(evidence.result)}。"
            )
    if not evidence_found:
        lines.append("没有可计算证据；请检查未解析属性。")
    lines.append("- 离子强度：`I = 0.5 × Σ(c_i × z_i²)`。")
    lines.append("- 摩尔浓度换算常数：`N_A / 10^24 = 0.602214076 molecules·L·mol⁻¹·nm⁻³`。")

    lines.extend(("", "## 风险、警告与错误", ""))
    for title, entries in (("风险", plan.risks), ("警告", plan.warnings), ("错误", plan.errors)):
        if entries:
            for entry in entries:
                lines.append(f"- **{title}**：{entry}")
        else:
            lines.append(f"- **{title}**：无")
    for component in plan.components:
        for warning in component.warnings:
            lines.append(f"- **组分警告 `{component.identifier}`**：{warning}")

    lines.extend(("", "## 阶段限制", "", f"> {_STAGE_LIMIT}", ""))
    return "\n".join(lines)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", delete=False,
            dir=path.parent, prefix=path.name + ".", suffix=".tmp",
        ) as handle:
            handle.write(text)
            temporary_name = handle.name
        Path(temporary_name).replace(path)
    except Exception:
        if temporary_name:
            Path(temporary_name).unlink(missing_ok=True)
        raise


def write_solution_plan_reports(plan: SolutionPlan, output_directory: Path) -> tuple[Path, Path]:
    """Atomically write UTF-8 JSON and Markdown planning reports."""

    output = Path(output_directory)
    json_path = output / "solution_plan.json"
    markdown_path = output / "solution_plan.md"
    payload = json.dumps(solution_plan_payload(plan), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    _atomic_write(json_path, payload)
    _atomic_write(markdown_path, render_solution_plan_markdown(plan))
    return json_path, markdown_path


__all__ = [
    "render_solution_plan_markdown",
    "solution_plan_payload",
    "write_solution_plan_reports",
]
