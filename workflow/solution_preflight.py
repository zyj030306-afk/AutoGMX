"""Shared, non-mutating solution parameter route assessment.

NEEDS_PARAMETERIZATION permits the explicit generation step, not production
MD. READY is only returned after the supplied topology/coordinates validate.
Tool capabilities must describe the selected backend, not the GUI host.
"""
from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Mapping, Any

from .config import PROTEIN_FORCEFIELD_FAMILIES


class SolutionComponentParameterStatus(str, Enum):
    NOT_REQUIRED = "NOT_REQUIRED"
    READY_REVIEWED = "READY_REVIEWED"
    READY_AUTO_GENERATED = "READY_AUTO_GENERATED"
    NEEDS_PARAMETERIZATION = "NEEDS_PARAMETERIZATION"
    NEEDS_USER_CHOICE = "NEEDS_USER_CHOICE"
    INCOMPATIBLE_FORCEFIELD = "INCOMPATIBLE_FORCEFIELD"
    TOOLCHAIN_MISSING = "TOOLCHAIN_MISSING"
    VALIDATION_FAILED = "VALIDATION_FAILED"


class SolutionComponentPreflight:
    @staticmethod
    def evaluate(solution: Mapping[str, Any], protein_forcefield: str, *,
                 available_tools: Mapping[str, bool] | None = None) -> dict[str, Any]:
        family = PROTEIN_FORCEFIELD_FAMILIES.get(str(protein_forcefield).lower())
        organic = solution.get("category") == "organic-solvent"
        category = "ORGANIC_COSOLVENT" if organic else "MOLECULAR_ION"
        label = "有机共溶剂" if organic else "分子离子"
        prefix = "COSOLVENT" if organic else "MOLECULAR_ION"
        mode = str(solution.get("parameterization") or "import").lower()
        component = str(solution.get("component") or "未命名")
        amount = float(solution.get("amount") or 0)
        result = dict(component=component, category=category, requested_amount=amount,
                      unit=solution.get("unit"), protein_forcefield_family=family,
                      parameterization_mode=mode, recommended_mode="acpype" if family == "amber" else "import",
                      missing_requirements=[], warnings=[], can_proceed=False)
        def finish(status, message, error=None, *, proceed=False):
            return {**result, "status": status, "message": message,
                    "error_code": error, "can_proceed": proceed}
        manifest_path = solution.get("parameter_manifest")
        if manifest_path:
            try:
                import json
                manifest = json.loads(Path(str(manifest_path)).read_text(encoding="utf-8"))
                expected_id = component.strip().lower().replace(" ", "_")
                if manifest.get("species_id") != expected_id:
                    return finish("IDENTITY_MISMATCH", f"{label}{component}：参数 manifest 属于 {manifest.get('species_id') or 'unknown'}。", prefix + "_PARAMETER_IDENTITY_MISMATCH")
                if manifest.get("complete") is not True or manifest.get("status") != "COMPLETE":
                    return finish("VALIDATION_FAILED", f"{label}{component}：参数 manifest 未完成验证。", prefix + "_TOPOLOGY_INVALID")
            except (OSError, ValueError, TypeError) as exc:
                return finish("VALIDATION_FAILED", f"{label}{component}：无法读取参数 manifest：{exc}", prefix + "_TOPOLOGY_INVALID")

        if amount == 0:
            return finish("NOT_REQUIRED", f"{label}{component}含量为零，无需参数。", proceed=True)
        if amount < 0:
            return finish("VALIDATION_FAILED", "组分含量不能为负数。", prefix + "_PARAMETER_MISSING")
        if mode not in {"import", "acpype"}:
            return finish("NEEDS_USER_CHOICE", "请明确选择自动 ACPYPE/GAFF2 或导入审定参数。",
                          prefix + "_PARAMETER_MISSING")
        if mode == "acpype":
            if family != "amber":
                return finish("INCOMPATIBLE_FORCEFIELD",
                              f"{label}{component}：当前蛋白力场 {protein_forcefield}；自动 ACPYPE/GAFF2 仅支持 AMBER，"
                              "请显式切换为导入当前力场兼容的 ITP/GRO/PRM。",
                              prefix + "_FORCEFIELD_INCOMPATIBLE")
            if not str(solution.get("smiles") or "").strip():
                return finish("VALIDATION_FAILED", f"{label}{component}：自动参数化需要明确的 SMILES。",
                              prefix + "_PARAMETER_MISSING")
            if available_tools is not None:
                result["missing_requirements"] = [
                    name for name in ("obabel", "acpype", "antechamber") if not available_tools.get(name)]
                if result["missing_requirements"]:
                    return finish("TOOLCHAIN_MISSING",
                                  f"{label}{component}：所选执行后端缺少 " +
                                  ", ".join(result["missing_requirements"]) +
                                  "；请配置 AmberTools/ACPYPE 环境，或切换为导入审定参数。",
                                  prefix + "_TOOLCHAIN_MISSING")
            else:
                result["warnings"].append("工具链尚未检测；参数化执行时按所选 native/WSL/Linux 后端检查。")
            return finish("NEEDS_PARAMETERIZATION",
                          f"{label}{component}：已选择自动 ACPYPE/GAFF2（AM1-BCC）；等待生成并验证拓扑。",
                          proceed=True)
        result["missing_requirements"] = [
            key for key in ("itp", "gro")
            if not solution.get(key) or not Path(str(solution[key])).is_file()]
        if result["missing_requirements"]:
            advice = ("可使用“自动 ACPYPE/GAFF2”（推荐），或导入 AMBER 兼容的 ITP/GRO。"
                      if family == "amber" else
                      f"自动 GAFF2 不适用于 {protein_forcefield}；请导入该力场兼容的 ITP/GRO/PRM。")
            return finish("NEEDS_USER_CHOICE",
                          f"{label}{component}（{amount:g} {solution.get('unit') or ''}）：当前为导入模式，缺少 " +
                          "/".join(result["missing_requirements"]).upper() + "。" + advice,
                          prefix + "_PARAMETER_MISSING")
        declared = str(solution.get("forcefield_family") or "").lower()
        if not family or declared != family:
            return finish("INCOMPATIBLE_FORCEFIELD",
                          f"{label}{component}：参数家族 {declared or '未确认'} 与系统 {family or protein_forcefield} 不兼容。",
                          prefix + "_FORCEFIELD_INCOMPATIBLE")
        # Validate in place without copying or launching chemistry software.
        from .ligand import validate_ligand_files, parse_gro_residue_instances
        from .errors import ValidationError
        try:
            itp, gro = Path(str(solution["itp"])), Path(str(solution["gro"]))
            files = validate_ligand_files(itp, gro)
            if len(parse_gro_residue_instances(gro)) != 1:
                raise ValidationError("GRO 必须只含一个单残基分子")
            expected_charge = 0 if organic else int(solution.get("molecular_ion_charge") or 0)
            if abs(files.net_charge - expected_charge) > 1e-4:
                return finish("VALIDATION_FAILED",
                              f"{label}{component}：拓扑净电荷 {files.net_charge:g} 与形式电荷 {expected_charge:g} 不符。",
                              prefix + "_CHARGE_INVALID")
            if solution.get("prm") and not Path(str(solution["prm"])).is_file():
                raise ValidationError("指定的 PRM 文件不存在")
        except (OSError, ValueError, ValidationError) as exc:
            return finish("VALIDATION_FAILED", f"{label}{component}：{exc}", prefix + "_TOPOLOGY_INVALID")
        return finish("READY_REVIEWED", f"{label}{component}：导入 ITP/GRO 基础一致性校验通过；构建时继续完整校验。",
                      proceed=True)
