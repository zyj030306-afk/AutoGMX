"""Force-field-aware solvent planning and auditable recommendations."""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any, Mapping, Sequence

from .components import Component
from .config import (
    FORCEFIELD_WATER_MODELS,
    PROTEIN_FORCEFIELD_FAMILIES,
    has_multicomponent_solution_schema,
    solution_recipe_definition,
    salt_definition,
    solution_definition,
)
from .phosphate_buffer import phosphate_buffer_definition
from .explicit_buffer import explicit_buffer_definition


_LEGACY_BUFFER_PRESETS: dict[str, dict[str, Any]] = {
    "none": {
        "label": "无/不记录", "recommended_pH_ranges": (),
        "pka": "—", "typical_mM_range": (0, 0), "note": "不记录实验缓冲液。",
    },
    "phosphate": {
        "label": "磷酸盐（K2HPO4/KH2PO4）", "recommended_pH_ranges": ((5.8, 8.0),),
        "pka": "pKa2≈7.20", "typical_mM_range": (10, 100),
        "note": "唯一内置显式装箱路线；必须导入与蛋白力场同家族的 H2PO4-/HPO4^2- 审定参数。",
        "explicit_supported": True,
    },
    "PBS": {
        "label": "PBS（磷酸盐缓冲盐水）", "recommended_pH_ranges": ((7.2, 7.6),),
        "pka": "phosphate pKa2≈7.20", "typical_mM_range": (5, 20),
        "note": "仅记录缓冲体系；NaCl/KCl 浓度仍在独立的体相盐栏设置，避免重复计数。",
    },
    "Tris": {
        "label": "Tris / Tris-HCl", "recommended_pH_ranges": ((7.0, 9.0),),
        "pka": "≈8.06 (25 °C)", "typical_mM_range": (10, 100),
        "note": "pKa 对温度较敏感；记录实验温度并复核质子化状态。",
    },
    "HEPES": {
        "label": "HEPES", "recommended_pH_ranges": ((6.8, 8.2),),
        "pka": "≈7.48", "typical_mM_range": (10, 100), "note": "常用 Good's buffer；默认仅记录。",
    },
    "MOPS": {
        "label": "MOPS", "recommended_pH_ranges": ((6.5, 7.9),),
        "pka": "≈7.20", "typical_mM_range": (10, 100), "note": "常用 Good's buffer；默认仅记录。",
    },
    "MES": {
        "label": "MES", "recommended_pH_ranges": ((5.5, 6.7),),
        "pka": "≈6.15", "typical_mM_range": (10, 100), "note": "适合弱酸性条件；默认仅记录。",
    },
    "PIPES": {
        "label": "PIPES", "recommended_pH_ranges": ((6.1, 7.5),),
        "pka": "≈6.76", "typical_mM_range": (10, 100), "note": "常用 Good's buffer；默认仅记录。",
    },
    "BES": {
        "label": "BES", "recommended_pH_ranges": ((6.4, 7.8),),
        "pka": "≈7.09", "typical_mM_range": (10, 100), "note": "常用 Good's buffer；默认仅记录。",
    },
    "TES": {
        "label": "TES", "recommended_pH_ranges": ((6.8, 8.2),),
        "pka": "≈7.40", "typical_mM_range": (10, 100), "note": "常用 Good's buffer；默认仅记录。",
    },
    "TAPS": {
        "label": "TAPS", "recommended_pH_ranges": ((7.7, 9.1),),
        "pka": "≈8.44", "typical_mM_range": (10, 100), "note": "适合弱碱性条件；默认仅记录。",
    },
    "CHES": {
        "label": "CHES", "recommended_pH_ranges": ((8.6, 10.0),),
        "pka": "≈9.3", "typical_mM_range": (10, 100), "note": "适合碱性条件；默认仅记录。",
    },
    "CAPS": {
        "label": "CAPS", "recommended_pH_ranges": ((9.7, 11.1),),
        "pka": "≈10.4", "typical_mM_range": (10, 100), "note": "适合较强碱性条件；默认仅记录。",
    },
    "acetate": {
        "label": "乙酸/乙酸盐", "recommended_pH_ranges": ((3.6, 5.6),),
        "pka": "≈4.76", "typical_mM_range": (10, 200), "note": "默认仅记录；对离子另行审查。",
    },
    "citrate": {
        "label": "柠檬酸/柠檬酸盐", "recommended_pH_ranges": ((3.0, 6.2),),
        "pka": "≈3.13/4.76/6.40", "typical_mM_range": (10, 200),
        "note": "多质子体系且可络合金属；金属体系必须人工复核。",
    },
    "citrate-phosphate": {
        "label": "柠檬酸-磷酸盐（McIlvaine）", "recommended_pH_ranges": ((2.6, 7.6),),
        "pka": "multi-component", "typical_mM_range": (20, 200),
        "note": "混合缓冲体系，仅记录实验条件；不会自动拆分并装箱。",
    },
    "glycine": {
        "label": "甘氨酸缓冲液", "recommended_pH_ranges": ((2.2, 3.6), (8.6, 10.6)),
        "pka": "≈2.35/9.78", "typical_mM_range": (10, 200),
        "note": "有两个分离的常用缓冲区间；默认仅记录。",
    },
    "histidine": {
        "label": "组氨酸缓冲液", "recommended_pH_ranges": ((5.5, 7.4),),
        "pka": "imidazole pKa≈6.0", "typical_mM_range": (10, 100),
        "note": "蛋白制剂中常用；默认仅记录。",
    },
    "succinate": {
        "label": "琥珀酸/琥珀酸盐", "recommended_pH_ranges": ((3.2, 6.6),),
        "pka": "≈4.21/5.64", "typical_mM_range": (10, 200), "note": "二元酸体系；默认仅记录。",
    },
    "bicarbonate": {
        "label": "碳酸氢盐/碳酸盐", "recommended_pH_ranges": ((6.1, 8.3), (9.3, 11.0)),
        "pka": "≈6.35/10.33", "typical_mM_range": (10, 100),
        "note": "与 CO2 分压和气液平衡耦合；固定组成 MD 不能自动再现实验开放体系。",
    },
    "borate": {
        "label": "硼酸/硼酸盐", "recommended_pH_ranges": ((8.0, 10.0),),
        "pka": "≈9.24", "typical_mM_range": (10, 100),
        "note": "可与顺式二醇等基团络合；含糖/核酸体系需人工评估。",
    },
}
# UTF-8 source of truth used by both the menu and reports.  The legacy table is
# retained only so old packaged patches remain reviewable; it is not read.
BUFFER_PRESETS: dict[str, dict[str, Any]] = {
    "none": {
        "label": "无/不记录", "recommended_pH_ranges": (), "pka": "—",
        "typical_mM_range": (0, 0), "note": "不记录实验缓冲液。",
    },
    "phosphate": {
        "label": "磷酸盐（K2HPO4/KH2PO4）", "recommended_pH_ranges": ((5.8, 8.0),),
        "pka": "pKa2≈7.20", "typical_mM_range": (10, 100),
        "note": "可显式装箱；AMBER 路线可自动生成两种固定质子化磷酸根的候选参数。",
    },
    "PBS": {
        "label": "PBS（磷酸盐缓冲盐水）", "recommended_pH_ranges": ((7.2, 7.6),),
        "pka": "phosphate pKa2≈7.20", "typical_mM_range": (5, 20),
        "note": "缓冲形态可显式加入；NaCl/KCl 仍在体相盐栏独立设置，避免重复计数。",
    },
    "Tris": {"label": "Tris / Tris-HCl", "recommended_pH_ranges": ((7.0, 9.0),),
             "pka": "≈8.06（25 °C）", "typical_mM_range": (10, 100),
             "note": "pKa 对温度敏感；显式模式会固定质子化形态。"},
    "HEPES": {"label": "HEPES", "recommended_pH_ranges": ((6.8, 8.2),),
              "pka": "≈7.48", "typical_mM_range": (10, 100),
              "note": "Good's buffer；可自动生成两种固定质子化形态。"},
    "MOPS": {"label": "MOPS", "recommended_pH_ranges": ((6.5, 7.9),),
             "pka": "≈7.20", "typical_mM_range": (10, 100),
             "note": "Good's buffer；可显式装箱。"},
    "MES": {"label": "MES", "recommended_pH_ranges": ((5.5, 6.7),),
            "pka": "≈6.15", "typical_mM_range": (10, 100),
            "note": "适合弱酸性条件；可显式装箱。"},
    "PIPES": {"label": "PIPES", "recommended_pH_ranges": ((6.1, 7.5),),
              "pka": "≈6.76", "typical_mM_range": (10, 100),
              "note": "Good's buffer；可显式装箱。"},
    "BES": {"label": "BES", "recommended_pH_ranges": ((6.4, 7.8),),
            "pka": "≈7.09", "typical_mM_range": (10, 100),
            "note": "Good's buffer；可显式装箱。"},
    "TES": {"label": "TES", "recommended_pH_ranges": ((6.8, 8.2),),
            "pka": "≈7.40", "typical_mM_range": (10, 100),
            "note": "Good's buffer；可显式装箱。"},
    "TAPS": {"label": "TAPS", "recommended_pH_ranges": ((7.7, 9.1),),
             "pka": "≈8.44", "typical_mM_range": (10, 100),
             "note": "适合弱碱性条件；可显式装箱。"},
    "CHES": {"label": "CHES", "recommended_pH_ranges": ((8.6, 10.0),),
             "pka": "≈9.30", "typical_mM_range": (10, 100),
             "note": "适合碱性条件；可显式装箱。"},
    "CAPS": {"label": "CAPS", "recommended_pH_ranges": ((9.7, 11.1),),
             "pka": "≈10.40", "typical_mM_range": (10, 100),
             "note": "适合较强碱性条件；可显式装箱。"},
    "acetate": {"label": "乙酸/乙酸盐", "recommended_pH_ranges": ((3.6, 5.6),),
                "pka": "≈4.76", "typical_mM_range": (10, 200),
                "note": "可显式加入乙酸与乙酸根固定形态。"},
    "citrate": {"label": "柠檬酸/柠檬酸盐", "recommended_pH_ranges": ((3.0, 6.2),),
                "pka": "≈3.13/4.76/6.40", "typical_mM_range": (10, 200),
                "note": "多质子且可能络合金属；金属体系需重点复核。"},
    "citrate-phosphate": {
        "label": "柠檬酸-磷酸盐（McIlvaine）", "recommended_pH_ranges": ((2.6, 7.6),),
        "pka": "多组分", "typical_mM_range": (20, 200),
        "note": "显式模式使用四种固定形态及用户确认的手动摩尔比例。",
    },
    "glycine": {"label": "甘氨酸缓冲液", "recommended_pH_ranges": ((2.2, 3.6), (8.6, 10.6)),
                "pka": "≈2.35/9.78", "typical_mM_range": (10, 200),
                "note": "具有两个常用缓冲区间；需核对所选质子化对。"},
    "histidine": {"label": "组氨酸缓冲液", "recommended_pH_ranges": ((5.5, 7.4),),
                  "pka": "咪唑 pKa≈6.0", "typical_mM_range": (10, 100),
                  "note": "常用于蛋白制剂；可显式装箱。"},
    "succinate": {"label": "琥珀酸/琥珀酸盐", "recommended_pH_ranges": ((3.2, 6.6),),
                  "pka": "≈4.21/5.64", "typical_mM_range": (10, 200),
                  "note": "二元酸体系；可显式装箱。"},
    "bicarbonate": {
        "label": "碳酸氢盐/碳酸盐", "recommended_pH_ranges": ((6.1, 8.3), (9.3, 11.0)),
        "pka": "≈6.35/10.33", "typical_mM_range": (10, 100),
        "note": "固定组成 MD 不会再现开放 CO2 气液平衡。",
    },
    "borate": {"label": "硼酸/硼酸盐", "recommended_pH_ranges": ((8.0, 10.0),),
               "pka": "≈9.24", "typical_mM_range": (10, 100),
               "note": "可能络合顺式二醇；含糖或核酸体系需重点复核。"},
}
BUFFER_NAMES = tuple(BUFFER_PRESETS)
_BUFFER_ALIASES = {
    "tris-hcl": "Tris", "tris": "Tris", "potassium-phosphate": "phosphate",
    "k2hpo4/kh2po4": "phosphate", "phosphate-buffered-saline": "PBS",
    "pbs": "PBS", "sodium-phosphate": "phosphate",
}


def buffer_preset(name: str) -> dict[str, Any]:
    """Return normalized, JSON-safe metadata without rejecting legacy custom names."""
    text = str(name or "none").strip()
    canonical = _BUFFER_ALIASES.get(text.lower(), text)
    if canonical not in BUFFER_PRESETS:
        for candidate in BUFFER_PRESETS:
            if candidate.lower() == canonical.lower():
                canonical = candidate
                break
    raw = BUFFER_PRESETS.get(canonical)
    if raw is None:
        return {
            "id": text, "label": text, "known": False,
            "recommended_pH_ranges": [], "pka": "not recorded",
            "typical_mM_range": [], "note": "自定义缓冲液名称；仅记录，需人工核对。",
            "explicit_supported": False,
        }
    return {
        "id": canonical,
        "label": str(raw["label"]),
        "known": True,
        "recommended_pH_ranges": [list(item) for item in raw["recommended_pH_ranges"]],
        "pka": str(raw["pka"]),
        "typical_mM_range": list(raw["typical_mM_range"]),
        "note": str(raw["note"]),
        "explicit_supported": canonical != "none",
    }


def buffer_supports_ph(preset: Mapping[str, Any], target_ph: float) -> bool:
    ranges = preset.get("recommended_pH_ranges", [])
    return not ranges or any(float(low) <= target_ph <= float(high) for low, high in ranges)
SYSTEM_TYPES = (
    "protein", "protein-ligand", "protein-protein", "DNA", "RNA",
    "enzyme-substrate", "metalloenzyme", "membrane-protein", "other",
)
METAL_RESIDUES = {
    "MG", "MG2", "CA", "CA2", "ZN", "ZN2", "FE", "FE2", "FE3",
    "MN", "CU", "CO", "NI",
}
WATER_MODEL_INFO = {
    "spc": {
        "sites": 3, "relative_cost": "low",
        "note": "GROMOS-compatible three-site model; use only with the matching force-field topology.",
    },
    "spce": {
        "sites": 3, "relative_cost": "low",
        "note": "Three-site model with improved bulk-water energetics; select only when validated for the force field.",
    },
    "tip3p": {
        "sites": 3, "relative_cost": "low",
        "note": "Common protein simulation model; CHARMM uses its own modified TIP3P topology.",
    },
    "tip4p": {
        "sites": 4, "relative_cost": "moderate",
        "note": "Four-site model with an extra virtual site and higher cost than three-site models.",
    },
}


def compatible_water_models(forcefield: str) -> tuple[str, ...]:
    """Return only water models accepted by the automated coordinate-box policy."""
    return FORCEFIELD_WATER_MODELS.get(str(forcefield).lower(), ())


def recommend_solvent_plan(
    config: Mapping[str, Any], components: Sequence[Component] = (),
) -> dict[str, Any]:
    """Build a cautious recommendation without claiming unperformed chemistry."""
    environment = config.get("environment", {})
    environment = environment if isinstance(environment, Mapping) else {}
    forcefield = config.get("forcefield", {})
    forcefield = forcefield if isinstance(forcefield, Mapping) else {}
    protein_forcefield = str(forcefield.get("protein") or "")
    water_model = str(forcefield.get("water") or "")
    water_options = compatible_water_models(protein_forcefield)
    system_type = str(environment.get("system_type") or "protein-ligand")
    buffer_cfg = environment.get("buffer", {})
    buffer_cfg = buffer_cfg if isinstance(buffer_cfg, Mapping) else {}
    special_cfg = environment.get("special_components", {})
    special_cfg = special_cfg if isinstance(special_cfg, Mapping) else {}
    canonical_recipe = None
    if has_multicomponent_solution_schema(config):
        canonical_recipe = solution_recipe_definition(config)
        from .solution_catalog import salt_record
        salt_items = []
        for request in canonical_recipe.salts:
            amount = 0.0 if request.target is None else float(request.target.value)
            unit = "mM" if request.target is None else request.target.unit
            salt_items.append({"id": request.identifier, "component": request.salt,
                               "amount": amount, "unit": unit,
                               "salt_record": bool(salt_record(request.salt))})
        first_salt = salt_items[0] if salt_items else None
        salt = {
            "component": first_salt["component"] if first_salt else None,
            "amount_mM": first_salt["amount"] if first_salt and first_salt["unit"] == "mM" else 0.0,
            "enabled": bool(salt_items and any(item["amount"] > 0 for item in salt_items)),
            "neutralize": bool(canonical_recipe.ions.neutralize),
            "items": salt_items,
        }
        solvent_items = [
            {"id": item.identifier, "component": item.species,
             "amount": float(item.target.value), "unit": item.target.unit,
             "residue_name": "MOH" if item.species.lower() == "methanol" else None}
            for item in canonical_recipe.solvents.cosolvents
        ]
        additive = {
            "category": "multi-component",
            "component": ", ".join(item["component"] for item in solvent_items) or None,
            "amount": solvent_items[0]["amount"] if len(solvent_items) == 1 else 0.0,
            "unit": solvent_items[0]["unit"] if len(solvent_items) == 1 else "mixed",
            "components": solvent_items,
            "salts": salt_items,
        }
    else:
        salt = salt_definition(config)
        additive = solution_definition(config)
    warnings: list[str] = []
    blocking: list[str] = []
    recommendations: list[str] = []

    if system_type == "membrane-protein":
        blocking.append(
            "膜蛋白不能使用普通水溶蛋白自动建盒流程；需要膜脂组成、取向和专用膜构建工作流。"
        )
    if not water_options:
        blocking.append(f"力场 {protein_forcefield!r} 没有内置审查过的自动水模型策略。")
    elif water_model not in water_options:
        blocking.append(
            f"水模型 {water_model!r} 与 {protein_forcefield!r} 的自动策略不兼容；"
            f"可选：{', '.join(water_options)}。"
        )
    else:
        if protein_forcefield.lower().startswith("charmm"):
            recommendations.append("CHARMM36 使用其配套 modified TIP3P 拓扑；界面值记录为 tip3p。")
        elif protein_forcefield.lower().startswith("gromos"):
            recommendations.append("GROMOS 自动路线使用 SPC。")
        else:
            recommendations.append(
                f"{protein_forcefield} 当前选择 {water_model}，属于内置兼容策略。"
            )

    target_ph = float(environment.get("ph", 7.4))
    recommendations.append(
        f"目标 pH {target_ph:g} 通过固定质子化状态体现，不通过添加 H+/OH- 设置。"
    )
    recommendations.append("His 的 HID/HIE/HIP、活性中心和配体附近可滴定残基必须人工复核。")

    buffer_name = str(buffer_cfg.get("name") or "none")
    buffer_mM = float(buffer_cfg.get("concentration_mM", 0) or 0)
    explicit_buffer = bool(buffer_cfg.get("explicit", False))
    preset = buffer_preset(buffer_name)
    phosphate = phosphate_buffer_definition(config)
    generic_buffer = explicit_buffer_definition(config)
    if buffer_name.lower() != "none" and buffer_mM > 0:
        recommendations.append(
            f"缓冲液预设：{preset['label']}；pKa 信息 {preset['pka']}。{preset['note']}"
        )
        if not preset["known"]:
            warnings.append(f"缓冲液 {buffer_name!r} 不在内置预设中；名称会保留，但条件需人工核对。")
        elif not buffer_supports_ph(preset, target_ph):
            ranges = " 或 ".join(
                f"{float(low):g}–{float(high):g}"
                for low, high in preset["recommended_pH_ranges"]
            )
            warnings.append(
                f"目标 pH {target_ph:g} 超出 {preset['label']} 的常用缓冲范围 {ranges}；"
                "请确认这不是选错缓冲液或录入错误。"
            )
        if explicit_buffer:
            if phosphate["enabled"]:
                recommendations.append(
                    "显式加入 K2HPO4/KH2PO4：两种磷酸阴离子使用审定拓扑，"
                    "按目标 pH/手动比例装箱并按 1:1、2:1 化学计量加入 K+。"
                )
                if float(additive["amount"]) > 0:
                    blocking.append(
                        "显式 K2HPO4/KH2PO4 暂不能与额外分子离子或有机共溶剂同时自动装箱；"
                        "请保留磷酸盐缓冲液和体相 NaCl/KCl，或使用人工预装配体系。"
                    )
            elif generic_buffer["enabled"]:
                if not generic_buffer["forms"] or not generic_buffer["confirmed"]:
                    blocking.append(
                        f"{preset['label']} 已请求显式装箱，但各质子化形态、比例、"
                        "形式电荷和审定 ITP/GRO 尚未完整确认。"
                    )
                else:
                    recommendations.append(
                        f"显式加入 {preset['label']}：按固定质子化形态及确认比例装箱，"
                        "再加入化学计量反离子；各形态均使用审定拓扑。"
                    )
                if float(additive["amount"]) > 0:
                    blocking.append(
                        "显式缓冲液暂不能与额外分子离子或有机共溶剂同时自动装箱；"
                        "请仅保留缓冲液和体相 NaCl/KCl，或使用人工预装配体系。"
                    )
            else:
                blocking.append(
                    f"请求显式加入 {buffer_name}，但当前自动构建器没有该缓冲分子的审定参数/"
                    "质子化与对离子模型；请提供人工预装配体系。"
                )
        else:
            recommendations.append(
                f"实验缓冲液 {buffer_name} {buffer_mM:g} mM 仅记录，不显式插入；"
                "使用目标 pH、显式水和盐近似。"
            )
            if buffer_mM >= 100:
                warnings.append("缓冲液浓度较高；若研究稳定性或竞争结合，应考虑经审定的显式模型。")

    if additive["category"] == "multi-component":
        for item in additive.get("components", []):
            if float(item.get("amount", 0) or 0) > 0:
                recommendations.append(
                    f"显式加入 {item.get('component')} {item.get('amount'):g} {item.get('unit')}，"
                    "并从最终坐标报告实际组成。"
                )
        for item in additive.get("salts", []):
            if float(item.get("amount", 0) or 0) > 0:
                label = str(item.get("component"))
                if label == "Tris-HCl":
                    recommendations.append(
                        "Tris-HCl 按固定 HTris+ + Cl- 盐模型执行；HTris+ 预溶剂分子插入，Cl- 由 genion 加入。"
                    )
                elif label == "NH4Cl":
                    recommendations.append(
                        "NH4Cl 按 NH4+ + Cl- 盐模型执行；NH4+ 预溶剂分子插入，Cl- 由 genion 加入。"
                    )
        recommendations.append("多组分 solution recipe 经过 canonical planner/execution plan 进入 builder。")
    elif additive["category"] == "organic-solvent" and float(additive["amount"]) > 0:
        if additive["unit"] == "% v/v" and float(additive["amount"]) < 1:
            warnings.append(
                "有机共溶剂低于 1% v/v；若不研究溶剂效应可选择忽略，但当前配置会显式加入。"
            )
        recommendations.append(
            f"显式加入 {additive['component']} {additive['amount']:g} {additive['unit']}，"
            "并从最终坐标报告实际组成。"
        )
    elif additive["category"] == "ion" and additive["component"] not in {"NaCl", "KCl"}:
        recommendations.append(
            f"{additive['component']} 作为经审定的多原子离子组分插入；"
            "其反离子与独立体相盐分别计数。"
        )
    salt_text = (
        f"{salt['component']} {salt['amount_mM']:g} mM"
        if salt.get("enabled", bool(salt.get("amount_mM", 0)))
        else "无体相盐（0 mM）"
    )
    recommendations.append(
        f"体相盐：{salt_text}；自动中和={'是' if salt['neutralize'] else '否'}。"
    )

    structural_water = [item for item in components if item.kind == "water"]
    bound_additives = [item for item in components if item.kind == "buffer/additive"]
    metals = [
        item for item in components
        if item.kind == "ion" and any(name.upper() in METAL_RESIDUES for name in item.residue_names)
    ]
    cofactors = [item for item in components if item.kind == "cofactor"]
    water_mode = str(special_cfg.get("structural_water") or "remove")
    if structural_water:
        if water_mode == "remove":
            warnings.append(f"识别到 {len(structural_water)} 个结构水组分；当前配置会删除。")
        elif water_mode in {"keep", "review-retain"}:
            recommendations.append(
                f"识别到 {len(structural_water)} 个结构水组分；全部作为已审核候选保留，"
                "pdb2gmx 将按所选水模型补全并核对拓扑。"
            )
        elif water_mode == "keep-active-site":
            cutoff = float(special_cfg.get("structural_water_cutoff_nm", 0.5) or 0.5)
            recommendations.append(
                f"识别到 {len(structural_water)} 个结构水组分；仅保留主配体/所选溶质 "
                f"{cutoff:g} nm 内候选，并在结构水审计报告中列出。"
            )
        else:
            blocking.append(
                f"未知结构水策略 {water_mode!r}；请选择删除、全部审核保留或活性位点距离筛选。"
            )
    if bound_additives:
        names = sorted({name for item in bound_additives for name in item.residue_names})
        warnings.append(
            "输入结构含缓冲/结晶添加剂 " + ", ".join(names)
            + "；当前会删除。若其位于口袋、参与催化或影响稳定性，应作为审定 Ligand/预装配体系处理。"
        )
    if metals:
        names = sorted({name for item in metals for name in item.residue_names})
        blocking.append(
            "识别到可能的结构/催化金属 " + ", ".join(names)
            + "；必须选择非键、键合、哑原子或专用金属中心模型，不能按普通 genion 处理。"
        )
    if cofactors:
        recommendations.append(
            f"识别到 {len(cofactors)} 个辅因子候选；只有被选入 Ligand 栏并具有兼容参数时才保留。"
        )

    return {
        "schema_version": 1,
        "system_type": system_type,
        "forcefield": protein_forcefield,
        "forcefield_family": PROTEIN_FORCEFIELD_FAMILIES.get(protein_forcefield.lower()),
        "water_model": water_model,
        "water_model_info": WATER_MODEL_INFO.get(water_model, {}),
        "compatible_water_models": list(water_options),
        "target_ph": target_ph,
        "protonation_method": "fixed-protonation-state/manual-active-site-review",
        "bulk_salt": salt,
        "buffer": {
            "name": buffer_name,
            "concentration_mM": buffer_mM,
            "explicit": explicit_buffer,
            "preset": preset,
            "potassium_phosphate": phosphate if phosphate["enabled"] else None,
            "explicit_model": generic_buffer if generic_buffer["enabled"] else None,
        },
        "explicit_additive": additive,
        "special_components": {
            "structural_water_components": len(structural_water),
            "metal_components": len(metals),
            "cofactor_components": len(cofactors),
            "buffer_or_additive_components": len(bound_additives),
            "policy": dict(special_cfg),
        },
        "recommendations": recommendations,
        "warnings": warnings,
        "blocking": blocking,
    }


def write_solvent_selection_report(plan: Mapping[str, Any], path: Path) -> Path:
    """Write both a readable Markdown report and adjacent machine JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Solvent Selection Report", "",
        f"- System type: {plan.get('system_type')}",
        f"- Force field: {plan.get('forcefield')}",
        f"- Water model: {plan.get('water_model')}",
        f"- Water model notes: {plan.get('water_model_info')}",
        f"- Compatible water models: {', '.join(plan.get('compatible_water_models', []))}",
        f"- Target pH: {plan.get('target_ph')}",
        f"- Protonation: {plan.get('protonation_method')}",
        f"- Bulk salt: {plan.get('bulk_salt')}",
        f"- Experimental buffer: {plan.get('buffer')}",
        f"- Explicit additive: {plan.get('explicit_additive')}",
        "", "## Recommendations", "",
        *(f"- {item}" for item in plan.get("recommendations", [])),
        "", "## Warnings", "",
        *(f"- {item}" for item in plan.get("warnings", [])),
        "", "## Blocking risks", "",
        *(f"- {item}" for item in plan.get("blocking", [])),
        "", "## Scope", "",
        "This report records requested conditions and automated decisions. It does not claim that "
        "an unparameterized buffer, metal center, cofactor or structural water was simulated.",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(dict(plan), indent=2, ensure_ascii=False), encoding="utf-8",
    )
    return path


def append_gromacs_command_evidence(report_path: Path, commands_log: Path) -> None:
    """Append all recorded GROMACS commands without inventing missing work."""
    if not report_path.is_file() or not commands_log.is_file():
        return
    marker = "\n## Recorded GROMACS commands\n"
    base = report_path.read_text(encoding="utf-8", errors="replace").split(marker, 1)[0].rstrip() + "\n"
    report_path.write_text(base, encoding="utf-8")
    commands: list[str] = []
    for raw in commands_log.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            continue
        command = [str(item) for item in record.get("command", [])]
        if not command:
            continue
        executable = Path(command[0]).name.lower()
        if executable in {"gmx", "gmx.exe", "gmx_mpi", "gmx_mpi.exe"}:
            commands.append(shlex.join(command))
    with report_path.open("a", encoding="utf-8") as handle:
        handle.write(marker + "\n")
        if commands:
            for command in commands:
                handle.write(f"- `{command.replace('`', '')}`\n")
        else:
            handle.write("- No completed GROMACS command was recorded at the time this report was generated.\n")
        handle.write("\nFull stdin/stdout/stderr evidence: `logs/commands.log`.\n")
