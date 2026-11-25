"""Pure planning and presentation metadata for iron-porphyrin routes."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

MCPB_REQUIRED_COMMANDS = ("MCPB.py", "tleap", "parmed")


@dataclass(frozen=True)
class HemeRouteOption:
    id: str
    title: str
    applicability: str
    advantages: tuple[str, ...]
    limitations: tuple[str, ...]
    automation: str
    eta_low_seconds: float
    eta_high_seconds: float
    status: str
    status_detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_ROUTES: dict[str, dict[str, Any]] = {
    "forcefield-template": {
        "title": "已验证 CHARMM/AMBER heme 模板",
        "applicability": "现有参数库精确覆盖当前氧化态、配位和轴向配体的结构 MD",
        "advantages": ("最快", "已有力场验证", "容易复现"),
        "limitations": ("只允许精确支持的化学状态", "不能描述成键或断键反应"),
        "automation": "高",
        "eta": (5 * 60.0, 20 * 60.0),
    },
    "mcpb": {
        "title": "MCPB.py + QM 自定义参数",
        "applicability": "无可靠模板、但目标仍是固定连接关系的经典长时间 MD",
        "advantages": ("覆盖非标准金属中心", "参数针对当前配位结构", "支持断点续跑"),
        "limitations": ("需要 QM 计算", "电荷、Hessian 和自旋态需要复核"),
        "automation": "中高",
        "eta": (2 * 3600.0, 12 * 3600.0),
    },
    "qmmm": {
        "title": "GROMACS–CP2K QM/MM",
        "applicability": "反应、电子态变化或成键/断键问题",
        "advantages": ("显式处理电子结构", "适合酶催化反应坐标", "任务可恢复"),
        "limitations": ("需要完整基础 MM 拓扑", "计算成本最高", "部分构建不含 CP2K"),
        "automation": "编排自动",
        "eta": (30 * 60.0, 120 * 60.0),
    },
}


def _chemistry_confirmed(center: Mapping[str, Any]) -> bool:
    return bool(
        center.get("state_confirmed")
        and center.get("axial_ligands_confirmed")
        and center.get("oxidation_state") is not None
        and center.get("spin_state") not in {None, "", "unconfirmed"}
        and center.get("coordination_number") is not None
        and center.get("confirmed_ph") is not None
    )


def _capability(
    capabilities: Mapping[str, Any], route_id: str,
) -> tuple[str, str]:
    row = capabilities.get(route_id)
    if isinstance(row, Mapping):
        return str(row.get("status") or "unknown"), str(row.get("detail") or "")
    if route_id == "forcefield-template":
        return (
            ("available", "检测到精确模板")
            if bool(capabilities.get("template_exact"))
            else ("unavailable", "未检测到精确匹配模板")
        )
    if route_id == "mcpb":
        return (
            ("available", "MCPB.py/ParmEd 可用")
            if bool(capabilities.get("mcpb"))
            else ("missing", "缺少 MCPB.py/ParmEd 环境")
        )
    cp2k = capabilities.get("cp2k")
    if cp2k is False:
        return "unavailable", "当前 GROMACS 明确未启用 CP2K QM/MM"
    if not capabilities.get("base_topology"):
        return "missing", "尚未选择并验证基础 MM 拓扑"
    return (
        ("available", "CP2K QM/MM 可用")
        if cp2k is True
        else ("unknown", "需要短 QM/MM 冒烟测试确认当前构建")
    )


def route_options(
    center: Mapping[str, Any],
    capabilities: Mapping[str, Any] | None = None,
    objective: str = "structure-md",
) -> tuple[HemeRouteOption, ...]:
    """Return all routes without mutating or silently selecting configuration."""
    caps = capabilities or {}
    confirmed = _chemistry_confirmed(center)
    rows: list[HemeRouteOption] = []
    for route_id, metadata in _ROUTES.items():
        status, detail = _capability(caps, route_id)
        if not confirmed:
            status, detail = "unconfirmed", "请先确认 pH、氧化态、自旋态、配位数和轴向配体"
        elif objective == "reaction" and route_id == "qmmm" and status == "available":
            status, detail = "recommended", "目标包含反应或电子态变化"
        elif objective != "reaction" and route_id == "forcefield-template" and status == "available":
            status, detail = "recommended", "精确模板是可靠结构 MD 的最低成本路线"
        elif (
            objective != "reaction" and route_id == "mcpb" and status == "available"
            and not bool(caps.get("template_exact"))
        ):
            status, detail = "recommended", "没有精确模板，建议为经典 MD 生成定制参数"
        low, high = metadata["eta"]
        rows.append(HemeRouteOption(
            id=route_id,
            title=str(metadata["title"]),
            applicability=str(metadata["applicability"]),
            advantages=tuple(metadata["advantages"]),
            limitations=tuple(metadata["limitations"]),
            automation=str(metadata["automation"]),
            eta_low_seconds=float(low),
            eta_high_seconds=float(high),
            status=status,
            status_detail=detail,
        ))
    return tuple(rows)


def recommend_route(options: Sequence[HemeRouteOption]) -> str | None:
    for option in options:
        if option.status == "recommended":
            return option.id
    by_id = {item.id: item for item in options}
    return next(
        (
            route_id for route_id in ("forcefield-template", "mcpb", "qmmm")
            if route_id in by_id and by_id[route_id].status == "available"
        ),
        None,
    )


def heme_route_capabilities(
    config: Mapping[str, Any], environment: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Summarize read-only route capability without installing or executing."""
    optional = environment.get("optional_tools", {})
    optional = optional if isinstance(optional, Mapping) else {}
    heme = config.get("heme", {})
    heme = heme if isinstance(heme, Mapping) else {}
    centers = heme.get("centers", {})
    centers = centers if isinstance(centers, Mapping) else {}
    configured_templates = [
        Path(str(center.get("template_directory"))).expanduser()
        for center in centers.values()
        if isinstance(center, Mapping) and center.get("template_directory")
    ]
    template_ready = bool(configured_templates) and all(
        path.is_dir() and path.suffix.lower() == ".ff" for path in configured_templates
    )
    mcpb_ready = all(optional.get(tool) for tool in MCPB_REQUIRED_COMMANDS)
    capability_map = environment.get("gromacs_capabilities", {})
    capability_map = capability_map if isinstance(capability_map, Mapping) else {}
    cp2k = capability_map.get("qmmm_cp2k")
    base_selected = any(
        isinstance(center, Mapping)
        and str(center.get("route") or "") == "qmmm"
        and bool((center.get("qmmm") or {}).get("base_topology_mode"))
        for center in centers.values()
    )
    return {
        "forcefield-template": {
            "status": "available" if template_ready else "unknown",
            "detail": (
                "已选择完整本地 .ff；保存后执行精确化学状态校验"
                if template_ready else "保存后扫描 GROMACS 数据目录中的精确 heme 模板"
            ),
        },
        "mcpb": {
            "status": "available" if mcpb_ready else "missing",
            "detail": (
                "MCPB.py、TLeap 与 ParmEd 已检测"
                if mcpb_ready else "需要 AutoGMX AmberTools 环境中的 MCPB.py、TLeap 与 ParmEd"
            ),
        },
        "qmmm": {
            "status": (
                "available" if cp2k is True and base_selected
                else "unavailable" if cp2k is False
                else "unknown"
            ),
            "detail": (
                "当前 GROMACS 明确启用 CP2K QM/MM"
                if cp2k is True and base_selected
                else "当前 GROMACS 明确未启用 CP2K QM/MM"
                if cp2k is False
                else "需要基础拓扑及短 CP2K 冒烟测试确认"
            ),
        },
    }
