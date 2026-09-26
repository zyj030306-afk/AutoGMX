#!/usr/bin/env python3
"""AutoGMX command-line interface."""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import traceback
from pathlib import Path
from typing import Any

from workflow.charge import charge_from_itp, estimate_component_charge_automatically
from workflow.components import component_table, identify_components, selectable_components
from workflow.config import (
    AUTOMATIC_SALTS, MOLECULAR_ION_PRESETS, ORGANIC_SOLVENT_PRESETS,
    PROTEIN_FORCEFIELD_FAMILIES, default_config_path,
    load_config,
    load_yaml,
    save_yaml,
)
from workflow.errors import WorkflowCancelled, WorkflowError
from workflow.pipeline import (
    analyze, benchmark_project, parameterize_project, prepare_heme_routes,
    prepare_project, report,
    run_project, status, validate_project,
)
from workflow.solvent_selection import BUFFER_NAMES, SYSTEM_TYPES
from workflow.stage_status import settle_active_stages
from workflow.workflow_templates import (
    apply_workflow_template, available_workflow_templates,
)
from version import __version__


def setup_logging(log_file: Path | None = None, verbose: bool = False) -> None:
    """Configure console and optional workflow-file logging."""
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


def _admit_worker(
    config_path: Path, config: dict[str, Any], execution_id: str, *,
    stage: str, resume: bool,
) -> tuple[Path, dict[str, Any]]:
    """Validate and persist compute-worker ownership before workflow writes."""

    from server.execution import admit_worker_execution

    configured_root = os.environ.get("AUTOGMX_BUNDLE_ROOT")
    candidates = [Path(configured_root).expanduser()] if configured_root else []
    candidates.extend((config_path.resolve().parent.parent, Path(config["project"]["output_directory"])))
    authority_root = next(
        (candidate.resolve() for candidate in candidates
         if (candidate / ".autogmx-control" / "execution.json").is_file()),
        None,
    )
    if authority_root is None:
        raise WorkflowError("worker execution has no authoritative bundle metadata")
    authority = admit_worker_execution(
        authority_root,
        execution_id,
        scheduler_job_id=os.environ.get("SLURM_JOB_ID"),
        local_owner_token=os.environ.get("AUTOGMX_LOCAL_OWNER_TOKEN"),
        config_path=config_path,
        stage=stage,
        resume=resume,
    )
    runtime = config.setdefault("runtime", {})
    runtime["execution_id"] = execution_id
    runtime["execution_instance_id"] = execution_id
    runtime["execution_authority_root"] = str(authority_root)
    runtime["scheduler_job_id"] = authority.get("job_id")
    return authority_root, authority


def _bind_worker_workflow(root: Path, authority: dict[str, Any], execution_id: str) -> None:
    from workflow.state_machine.store import WorkflowStore

    accepted = authority["submission"]["accepted_evidence"]
    plan = accepted["execution_plan"]
    WorkflowStore(root).bind_execution(
        execution_id=execution_id,
        scheduler_project_id=str(authority["project_id"]),
        execution_plan_digest=str(authority["execution_plan_digest"]),
        expected_stages=tuple(str(item) for item in plan.get("stages", ())),
    )


def _complete_worker_workflow(root: Path, execution_id: str) -> None:
    from workflow.state_machine.store import WorkflowStore

    analysis_summaries = sorted((root / "analysis").glob("**/analysis_summary.json"))
    trajectories = sorted((root / "09_md").glob("**/*.xtc"))
    if not analysis_summaries or not trajectories:
        raise WorkflowError("worker completion lacks durable analysis/trajectory outputs")
    WorkflowStore(root).complete_execution(
        execution_id=execution_id,
        outputs=(*analysis_summaries, *trajectories),
    )


def _ask(prompt: str, default: str) -> str:
    value = input(f"{prompt} [{default}]: ").strip()
    return value or default


def _choose_components(components: list[Any], prompt: str) -> list[Any]:
    while True:
        raw = input(prompt).strip().replace("，", ",")
        try:
            indices = [int(item.strip()) - 1 for item in raw.split(",") if item.strip()]
            if not indices or len(set(indices)) != len(indices):
                raise ValueError
            if any(not 0 <= index < len(components) for index in indices):
                raise ValueError
            selected = [components[index] for index in indices]
            if any(not component.selectable for component in selected):
                print("水、简单离子和缓冲/结晶添加剂不能作为主要组分。")
                continue
            return selected
        except ValueError:
            print("请输入至少一个不同编号；可用逗号选择多个 Protein/Ligand 组分，例如 1,2,4。")


def _components_from_argument(components: list[Any], value: str) -> list[Any]:
    """Resolve one or more distinct components from IDs or one-based indices."""
    tokens = [item.strip() for item in value.replace("，", ",").split(",") if item.strip()]
    if not tokens or len(set(tokens)) != len(tokens):
        raise WorkflowError("--components must contain one or more distinct components")
    by_id = {component.id: component for component in components}
    selected: list[Any] = []
    for token in tokens:
        if token in by_id:
            component = by_id[token]
        elif token.isdigit() and 1 <= int(token) <= len(components):
            component = components[int(token) - 1]
        else:
            raise WorkflowError(f"Unknown component in --components: {token}")
        if not component.selectable:
            raise WorkflowError(f"Component is not selectable for MD: {component.id}")
        selected.append(component)
    return selected


def init_project(args: argparse.Namespace) -> Path:
    """Interactively recognize components and create a reproducible project YAML."""
    input_path = Path(args.input or input("请输入对接复合物结构路径: ").strip()).expanduser().resolve()
    if not input_path.is_file():
        raise WorkflowError(f"Input structure not found: {input_path}")
    output = Path(args.output or "md_project").expanduser().resolve()
    if output.exists() and any(output.iterdir()):
        raise WorkflowError(
            f"Output directory is not empty: {output}. Choose a new directory; existing results are never overwritten by init."
        )
    atoms, components = identify_components(input_path)
    available = selectable_components(components)
    if not any(item.kind in {"protein", "nucleic acid"} for item in available):
        raise WorkflowError("No selectable protein or nucleic-acid receptor was recognized")
    print("\n识别到以下组分：\n")
    print(component_table(components))
    requested_components = getattr(args, "components", None)
    if requested_components:
        selected = _components_from_argument(components, requested_components)
    elif args.non_interactive:
        first_polymer = next((item for item in available if item.kind in {"protein", "nucleic acid"}), None)
        first_non_polymer = next((item for item in available if item.kind not in {"protein", "nucleic acid"}), None)
        selected = []
        candidates = (
            (first_polymer,)
            if getattr(args, "protein_only", False)
            else (first_polymer, first_non_polymer)
        )
        for candidate in candidates:
            if candidate is not None and candidate not in selected:
                selected.append(candidate)
            if getattr(args, "protein_only", False) and selected:
                break
    else:
        selected = _choose_components(components, "请输入蛋白编号，或按“蛋白,Ligand”输入两个编号: ")
    if not selected or selected[0].kind not in {"protein", "nucleic acid"}:
        raise WorkflowError("The first selected component must be the protein/receptor")

    config = apply_workflow_template(
        load_yaml(default_config_path()),
        getattr(args, "workflow_template", None) or "standard_md",
    )
    config["project"].update({
        "name": args.name or output.name,
        "input_structure": f"../input/{input_path.name}",
        "output_directory": "..",
    })
    protein_ids = [
        component.id for component in selected
        if component.kind in {"protein", "nucleic acid"}
    ]
    ligand_ids = [component.id for component in selected if component.id not in protein_ids]
    selected_ids = [*protein_ids, *ligand_ids]
    primary_ligand = getattr(args, "primary_ligand", None) or (
        ligand_ids[0] if ligand_ids else None
    )
    if primary_ligand is not None and primary_ligand not in ligand_ids:
        raise WorkflowError("--primary-ligand must name one of the selected Ligand component IDs")
    candidate_ligands = [
        component for component in selected
        if component.id in ligand_ids and component.kind == "small-molecule ligand"
    ]
    allow_multiple_ligands = bool(getattr(args, "allow_multiple_ligands", False))
    if len(candidate_ligands) > 1 and not allow_multiple_ligands:
        raise WorkflowError(
            "Multiple candidate small molecules were selected. Choose one final ligand per project, "
            "or pass --allow-multiple-ligands only for a real simultaneous multi-ligand complex."
        )
    config["components"] = {
        "selected": selected_ids,
        "proteins": protein_ids,
        "ligands": ligand_ids,
        "protein": protein_ids[0],
        "ligand": ligand_ids[0] if ligand_ids else None,
        "primary_ligand": primary_ligand,
        "allow_multiple_ligands": allow_multiple_ligands,
        "mode": "protein-ligand" if ligand_ids else "protein-only",
        "component_1": protein_ids[0],
        "component_2": ligand_ids[0] if ligand_ids else None,
        "charge_estimates": {},
    }
    if not args.non_interactive:
        config["environment"]["ph"] = float(_ask("目标 pH（固定质子化状态，不是 constant-pH MD）", "7.4"))
        bulk_salt_component = _ask("体相盐 NaCl/KCl", "NaCl")
        no_external_salt = bulk_salt_component.strip().lower() in {"none", "no", "无", "无盐", "无其他盐"}
        if no_external_salt:
            config["environment"]["salt"] = {
                "enabled": False, "component": None, "amount_mM": 0.0, "neutralize": True,
            }
            bulk_salt_component = "NaCl"
        elif bulk_salt_component not in AUTOMATIC_SALTS:
            raise WorkflowError("体相盐必须是 NaCl 或 KCl；NH4Cl 请作为额外分子离子设置")
        if not no_external_salt:
            bulk_salt_mM = float(_ask("体相盐浓度 mM", "150"))
            config["environment"]["salt"] = {
                "enabled": bulk_salt_mM > 0,
                "component": bulk_salt_component,
                "amount_mM": bulk_salt_mM,
                "neutralize": True,
            }
        solution_choice = _ask(
            "额外溶液组分 none/molecular-ion/organic-solvent", "none",
        ).lower()
        if no_external_salt:
            solution_choice = "none"
        solution_category = "organic-solvent" if solution_choice == "organic-solvent" else "ion"
        solvent_itp = solvent_gro = solvent_prm = ""
        solvent_forcefield_family = None
        molecular_charge = counterion_charge = None
        counterion = None
        solution_parameterization = "import"
        solution_smiles = ""
        if solution_choice == "none":
            solution_component = bulk_salt_component
            solution_amount = 0.0
            solution_unit = "mM"
            incorporation = "automatic"
        elif solution_choice == "molecular-ion":
            solution_component = _ask("分子离子盐名称（如 NH4Cl）", "NH4Cl")
            solution_amount = float(_ask("分子离子盐浓度 mM", "150"))
            solution_unit = "mM"
            preset = MOLECULAR_ION_PRESETS.get(solution_component, {})
            molecular_charge = int(_ask(
                "分子离子形式电荷", str(preset.get("molecular_ion_charge", 1)),
            ))
            counterion = _ask(
                "配对单原子反离子 GROMACS 名称", str(preset.get("counterion", "CL")),
            ).upper()
            counterion_charge = int(_ask(
                "反离子形式电荷", str(preset.get("counterion_charge", -1)),
            ))
            if solution_amount > 0:
                solution_parameterization = _ask(
                    "分子离子参数方式 import/acpype（acpype=自动 GAFF2/AM1-BCC，仅 AMBER）", "import"
                ).lower()
            if solution_parameterization == "acpype":
                solution_smiles = _ask("分子离子 SMILES", str(preset.get("smiles", "[NH4+]")))
                solvent_forcefield_family = "amber"
            elif solution_amount > 0:
                solvent_itp = _ask("经审定、与所选力场兼容的分子离子 ITP", "")
                solvent_gro = _ask("分子离子单分子 GRO", "")
                solvent_prm = _ask("分子离子 PRM（可留空）", "")
                solvent_forcefield_family = _ask(
                    "分子离子参数来源家族 amber/charmm/opls/gromos（必须人工确认）", ""
                ).lower()
            incorporation = "automatic-reviewed" if solution_amount > 0 else "none"
        elif solution_choice == "organic-solvent":
            solution_component = _ask("有机共溶剂名称", "DMSO")
            solution_amount = float(_ask("有机共溶剂含量", "5"))
            solution_unit = _ask("含量单位 % v/v / % w/w / mol%", "% v/v")
            preset = ORGANIC_SOLVENT_PRESETS.get(solution_component, {})
            molar_mass = float(_ask(
                "摩尔质量 g/mol（用于分子数估算）",
                str(preset.get("molar_mass_g_mol", 78.13)),
            ))
            density = float(_ask(
                "密度 g/mL（用于分子数估算）",
                str(preset.get("density_g_ml", 1.095)),
            ))
            if solution_amount > 0:
                solution_parameterization = _ask(
                    "共溶剂参数方式 import/acpype（acpype=自动 GAFF2/AM1-BCC，仅 AMBER）", "import"
                ).lower()
            if solution_parameterization == "acpype":
                solution_smiles = _ask("共溶剂 SMILES", str(preset.get("smiles", "")))
                solvent_forcefield_family = "amber"
            elif solution_amount > 0:
                solvent_itp = _ask("经审定、与所选力场兼容的共溶剂 ITP", "")
                solvent_gro = _ask("共溶剂单分子 GRO", "")
                solvent_prm = _ask("共溶剂 PRM（可留空）", "")
                solvent_forcefield_family = _ask(
                    "共溶剂参数来源家族 amber/charmm/opls/gromos（必须人工确认）", ""
                ).lower()
            if solvent_forcefield_family not in {None, "amber", "charmm", "opls", "gromos"}:
                raise WorkflowError("共溶剂参数来源家族必须是 amber、charmm、opls 或 gromos")
            incorporation = "automatic-reviewed" if solution_amount > 0 else "none"
        else:
            raise WorkflowError("额外溶液组分类型必须是 none、molecular-ion 或 organic-solvent")
        config["environment"]["solution"] = {
            "category": solution_category,
            "component": solution_component,
            "amount": solution_amount,
            "unit": solution_unit,
            "incorporation": incorporation,
            "neutralize": True,
        }
        reviewed_solution = (
            solution_category == "organic-solvent" or solution_choice == "molecular-ion"
        )
        if reviewed_solution:
            solution_auto = solution_parameterization == "acpype" and solution_amount > 0
            config["environment"]["solution"].update({
                "parameterization": solution_parameterization,
                "smiles": solution_smiles if solution_auto else None,
                "itp": None if solution_auto else (str(Path(solvent_itp).expanduser().resolve()) if solvent_itp else None),
                "gro": None if solution_auto else (str(Path(solvent_gro).expanduser().resolve()) if solvent_gro else None),
                "prm": None if solution_auto else (str(Path(solvent_prm).expanduser().resolve()) if solvent_prm else None),
                "molar_mass_g_mol": molar_mass if solution_category == "organic-solvent" else None,
                "density_g_ml": density if solution_category == "organic-solvent" else None,
                "forcefield_family": solvent_forcefield_family,
                "molecular_ion_charge": molecular_charge,
                "counterion": counterion,
                "counterion_charge": counterion_charge,
            })
        config["forcefield"]["protein"] = _ask("蛋白力场", "amber99sb-ildn")
        system_family = PROTEIN_FORCEFIELD_FAMILIES.get(
            str(config["forcefield"]["protein"]).lower()
        )
        if reviewed_solution and solution_amount > 0:
            if solution_parameterization == "acpype":
                if system_family != "amber":
                    raise WorkflowError("自动 GAFF2 溶液参数化仅支持 AMBER 蛋白力场；请改用 AMBER 力场或导入路线")
                if not solution_smiles:
                    raise WorkflowError("自动参数化需要溶液分子 SMILES")
            elif solvent_forcefield_family != system_family:
                raise WorkflowError("溶液组分参数来源家族与所选系统力场不一致；请更换参数包或力场")
        config["forcefield"]["water"] = _ask("水模型", "tip3p")
        config["simulation"]["temperature_K"] = float(_ask(
            "温度 K", str(config["simulation"]["temperature_K"]),
        ))
        config["simulation"]["pressure_bar"] = float(_ask("压力 bar", "1.0"))
        config["simulation"]["production_time_ns"] = _ask("生产期时长（支持 ps/ns/us）", "100 ns")
        config["simulation"]["replicas"] = int(_ask(
            "独立重复数", str(config["simulation"]["replicas"]),
        ))
        config["hardware"]["use_gpu"] = _ask("使用 GPU？yes/no", "no").lower() in {"yes", "y", "true", "1"}
        non_polymers = [component for component in selected if component.kind not in {"protein", "nucleic acid"}]
        if non_polymers:
            method = _ask("配体参数方式 import/acpype", "import").lower()
            ligand_family = (
                _ask("导入配体参数来源家族 amber/charmm/opls/gromos（必须人工确认）", "").lower()
                if method == "import" else "amber"
            )
            if ligand_family not in {"amber", "charmm", "opls", "gromos"}:
                raise WorkflowError("导入配体参数来源家族必须是 amber、charmm、opls 或 gromos")
            if ligand_family != system_family:
                raise WorkflowError("配体参数来源家族与所选系统力场不一致")
            config["ligand"]["parameterization"] = method
            config["forcefield"]["ligand"] = (
                "gaff2" if method == "acpype"
                else f"user-{ligand_family}"
            )
            config["ligands"] = {}
            for component in non_polymers:
                result = estimate_component_charge_automatically(
                    input_path, atoms, component, float(config["environment"]["ph"])
                )
                item = {
                    "parameterization": method,
                    "forcefield_family": ligand_family,
                    "net_charge": None,
                    "charge_source": result.source,
                }
                if method == "import":
                    item["itp"] = input(f"{component.label} 的 ITP 绝对路径: ").strip() or None
                    item["gro"] = input(f"{component.label} 的 GRO 路径（可留空）: ").strip() or None
                    item["prm"] = input(f"{component.label} 的 PRM 路径（可留空）: ").strip() or None
                    for key in ("itp", "gro", "prm"):
                        if item.get(key):
                            item[key] = str(Path(str(item[key])).expanduser().resolve())
                    if item["itp"]:
                        result = charge_from_itp(Path(str(item["itp"])))
                        item["charge_source"] = result.source
                item["net_charge"] = int(round(result.net_charge)) if result.net_charge is not None else None
                config["components"]["charge_estimates"][component.id] = result.as_dict()
                print(f"自动电荷：{component.label} -> {result.net_charge if result.net_charge is not None else '拓扑阶段确定'} ({result.source})")
                config["ligands"][component.id] = item
            config["ligand"].update(config["ligands"][non_polymers[0].id])
            if _ask("对其中一个底物执行 xTB QM 单点计算？yes/no", "no").lower() in {"yes", "y", "true", "1"}:
                for index, component in enumerate(non_polymers, 1):
                    print(f"[{index}] {component.label}")
                target_index = int(_ask("QM 底物编号", "1")) - 1
                if not 0 <= target_index < len(non_polymers):
                    raise WorkflowError("QM 底物编号无效")
                target = non_polymers[target_index]
                config["qm"].update({
                    "enabled": True,
                    "target_component": target.id,
                    "method": _ask("xTB 方法 gfn1/gfn2", "gfn2").lower(),
                    "charge": config["ligands"][target.id]["net_charge"],
                    "unpaired_electrons": int(_ask("未配对电子数", "0")),
                    "solvent": _ask("隐式溶剂 water/none", "water").lower(),
                })
        else:
            config["forcefield"]["ligand"] = f"user-{system_family}"
        for component in selected:
            if component.id in config["components"]["charge_estimates"]:
                continue
            result = estimate_component_charge_automatically(
                input_path, atoms, component, float(config["environment"]["ph"])
            )
            config["components"]["charge_estimates"][component.id] = result.as_dict()
        print("\n参数摘要：")
        print(json.dumps(config, indent=2, ensure_ascii=False))
        if not args.yes and input("确认生成项目配置？[y/N]: ").strip().lower() not in {"y", "yes"}:
            raise WorkflowError("Initialization cancelled; no project files were written.")
    else:
        if getattr(args, "system_type", None):
            config["environment"]["system_type"] = args.system_type
        if getattr(args, "buffer", None):
            config["environment"]["buffer"] = {
                "name": args.buffer,
                "concentration_mM": float(getattr(args, "buffer_mM", None) or 0),
                "explicit": bool(getattr(args, "explicit_buffer", False)),
                "rationale": "CLI requested buffer",
            }
        if getattr(args, "no_external_salt", False):
            if getattr(args, "bulk_salt", None) or getattr(args, "solution_category", None):
                raise WorkflowError("--no-external-salt cannot be combined with --bulk-salt or --solution-category")
            config["environment"]["salt"] = {
                "enabled": False,
                "component": None,
                "amount_mM": 0.0,
                "neutralize": not bool(getattr(args, "no_neutralize", False)),
            }
            config["environment"]["solution"] = {
                "category": "ion", "component": "NaCl", "amount": 0,
                "unit": "mM", "incorporation": "automatic",
                "neutralize": not bool(getattr(args, "no_neutralize", False)),
            }
        elif getattr(args, "bulk_salt", None):
            config["environment"]["salt"] = {
                "enabled": bool(float(getattr(args, "bulk_salt_mM", None) or 0) > 0),
                "component": args.bulk_salt,
                "amount_mM": float(getattr(args, "bulk_salt_mM", None) or 0),
                "neutralize": not bool(getattr(args, "no_neutralize", False)),
            }
        solution_category = getattr(args, "solution_category", None)
        if solution_category:
            solution_component = getattr(args, "solution_component", None) or (
                "NaCl" if solution_category == "ion" else "DMSO"
            )
            solution_amount = float(getattr(args, "solution_amount", None) or 0)
            solution_parameterization = getattr(args, "solvent_parameterization", None) or "import"
            solution_smiles = str(getattr(args, "solvent_smiles", None) or "")
            solution_auto = solution_amount > 0 and solution_parameterization == "acpype"
            if solution_category == "ion":
                if solution_component in AUTOMATIC_SALTS:
                    # Legacy --solution-* NaCl/KCl flags configure the
                    # independent bulk salt; no duplicate extra component is
                    # retained in the new schema.
                    config["environment"]["salt"] = {
                        "component": solution_component,
                        "amount_mM": solution_amount,
                        "neutralize": not bool(getattr(args, "no_neutralize", False)),
                    }
                    config["environment"]["solution"] = {
                        "category": "ion", "component": solution_component,
                        "amount": 0, "unit": "mM",
                        "incorporation": "automatic",
                        "neutralize": not bool(getattr(args, "no_neutralize", False)),
                    }
                else:
                    preset = MOLECULAR_ION_PRESETS.get(solution_component, {})
                    system_family = PROTEIN_FORCEFIELD_FAMILIES.get(
                        str(config["forcefield"]["protein"]).lower()
                    )
                    ion_smiles = solution_smiles or str(preset.get("smiles", ""))
                    if solution_auto:
                        if system_family != "amber":
                            raise WorkflowError(
                                "Automatic GAFF2 molecular-ion parameterization requires the AMBER protein route"
                            )
                        if not ion_smiles:
                            raise WorkflowError(
                                "--solvent-smiles is required for automatic parameterization of a custom molecular ion"
                            )
                    elif solution_amount > 0 and (
                        not getattr(args, "solvent_itp", None)
                        or not getattr(args, "solvent_gro", None)
                        or not getattr(args, "solvent_forcefield_family", None)
                    ):
                        raise WorkflowError(
                            "A non-zero molecular-ion concentration requires --solvent-itp, --solvent-gro "
                            "and --solvent-forcefield-family, or --solvent-parameterization acpype"
                        )
                    config["environment"]["solution"] = {
                        "category": "ion", "component": solution_component,
                        "amount": solution_amount, "unit": "mM",
                        "incorporation": "automatic-reviewed" if solution_amount > 0 else "none",
                        "neutralize": True,
                        "parameterization": solution_parameterization,
                        "smiles": ion_smiles if solution_auto else None,
                        "itp": None if solution_auto else (str(Path(args.solvent_itp).expanduser().resolve()) if getattr(args, "solvent_itp", None) else None),
                        "gro": None if solution_auto else (str(Path(args.solvent_gro).expanduser().resolve()) if getattr(args, "solvent_gro", None) else None),
                        "prm": None if solution_auto else (str(Path(args.solvent_prm).expanduser().resolve()) if getattr(args, "solvent_prm", None) else None),
                        "forcefield_family": system_family if solution_auto else getattr(args, "solvent_forcefield_family", None),
                        "molecular_ion_charge": int(
                            getattr(args, "molecular_ion_charge", None)
                            if getattr(args, "molecular_ion_charge", None) is not None
                            else preset.get("molecular_ion_charge", 1)
                        ),
                        "counterion": str(
                            getattr(args, "counterion", None) or preset.get("counterion", "CL")
                        ).upper(),
                        "counterion_charge": int(
                            getattr(args, "counterion_charge", None)
                            if getattr(args, "counterion_charge", None) is not None
                            else preset.get("counterion_charge", -1)
                        ),
                    }
                    if (
                        solution_amount > 0
                        and not solution_auto
                        and getattr(args, "solvent_forcefield_family", None) != system_family
                    ):
                        raise WorkflowError(
                            "--solvent-forcefield-family must match the selected system force-field family"
                        )
            else:
                preset = ORGANIC_SOLVENT_PRESETS.get(solution_component, {})
                solvent_family = getattr(args, "solvent_forcefield_family", None)
                system_family = PROTEIN_FORCEFIELD_FAMILIES.get(
                    str(config["forcefield"]["protein"]).lower()
                )
                cosolvent_smiles = solution_smiles or str(preset.get("smiles", ""))
                if solution_auto:
                    if system_family != "amber":
                        raise WorkflowError(
                            "Automatic GAFF2 co-solvent parameterization requires the AMBER protein route"
                        )
                    if not cosolvent_smiles:
                        raise WorkflowError(
                            "--solvent-smiles is required for automatic parameterization of a custom co-solvent"
                        )
                elif solution_amount > 0 and (
                    not getattr(args, "solvent_itp", None)
                    or not getattr(args, "solvent_gro", None)
                    or not getattr(args, "solvent_forcefield_family", None)
                ):
                    raise WorkflowError(
                        "Non-zero organic solvent content requires --solvent-itp, --solvent-gro "
                        "and --solvent-forcefield-family, or --solvent-parameterization acpype"
                    )
                if solution_amount > 0 and not solution_auto and solvent_family != system_family:
                    raise WorkflowError(
                        "--solvent-forcefield-family must match the selected system force-field family"
                    )
                config["environment"]["solution"] = {
                    "category": "organic-solvent", "component": solution_component,
                    "amount": solution_amount,
                    "unit": getattr(args, "solution_unit", None) or "% v/v",
                    "incorporation": "automatic-reviewed" if solution_amount > 0 else "none",
                    "neutralize": True,
                    "parameterization": solution_parameterization,
                    "smiles": cosolvent_smiles if solution_auto else None,
                    "itp": None if solution_auto else (str(Path(args.solvent_itp).expanduser().resolve()) if getattr(args, "solvent_itp", None) else None),
                    "gro": None if solution_auto else (str(Path(args.solvent_gro).expanduser().resolve()) if getattr(args, "solvent_gro", None) else None),
                    "prm": None if solution_auto else (str(Path(args.solvent_prm).expanduser().resolve()) if getattr(args, "solvent_prm", None) else None),
                    "molar_mass_g_mol": float(
                        getattr(args, "solvent_molar_mass", None)
                        or preset.get("molar_mass_g_mol", 0)
                    ),
                    "density_g_ml": float(
                        getattr(args, "solvent_density", None)
                        or preset.get("density_g_ml", 0)
                    ),
                    "forcefield_family": system_family if solution_auto else solvent_family,
                }
        non_polymers = [component for component in selected if component.kind not in {"protein", "nucleic acid"}]
        if non_polymers:
            method = getattr(args, "ligand_method", None) or ("import" if os.name == "nt" else "acpype")
            if method == "import" and len(non_polymers) > 1:
                raise WorkflowError("Non-interactive import accepts one parameter set only; use per-component YAML for two small molecules")
            if method == "import" and not getattr(args, "ligand_itp", None):
                raise WorkflowError("--ligand-itp is required with --ligand-method import")
            system_family = PROTEIN_FORCEFIELD_FAMILIES.get(
                str(config["forcefield"]["protein"]).lower()
            )
            ligand_family = (
                getattr(args, "ligand_forcefield_family", None) if method == "import" else "amber"
            )
            if method == "import" and not ligand_family:
                raise WorkflowError(
                    "--ligand-forcefield-family is required with --ligand-method import"
                )
            if ligand_family != system_family:
                raise WorkflowError(
                    "Ligand parameter family must match the selected system force-field family"
                )
            config["ligand"]["parameterization"] = method
            config["forcefield"]["ligand"] = (
                "gaff2" if method == "acpype"
                else f"user-{ligand_family}"
            )
            config["ligands"] = {}
            for component in non_polymers:
                result = estimate_component_charge_automatically(
                    input_path, atoms, component, float(config["environment"]["ph"])
                )
                item: dict[str, Any] = {
                    "parameterization": method,
                    "forcefield_family": ligand_family,
                    "net_charge": int(round(result.net_charge)) if result.net_charge is not None else None,
                    "charge_source": result.source,
                    "itp": None,
                    "gro": None,
                    "prm": None,
                }
                if method == "import":
                    for key, raw in (
                        ("itp", getattr(args, "ligand_itp", None)),
                        ("gro", getattr(args, "ligand_gro", None)),
                        ("prm", getattr(args, "ligand_prm", None)),
                    ):
                        if raw:
                            item[key] = str(Path(raw).expanduser().resolve())
                    result = charge_from_itp(Path(str(item["itp"])))
                    item["net_charge"] = int(round(float(result.net_charge)))
                    item["charge_source"] = result.source
                config["components"]["charge_estimates"][component.id] = result.as_dict()
                config["ligands"][component.id] = item
            config["ligand"].update(config["ligands"][non_polymers[0].id])
        for component in selected:
            if component.id in config["components"]["charge_estimates"]:
                continue
            result = estimate_component_charge_automatically(
                input_path, atoms, component, float(config["environment"]["ph"])
            )
            config["components"]["charge_estimates"][component.id] = result.as_dict()

    (output / "input").mkdir(parents=True, exist_ok=True)
    (output / "config").mkdir(parents=True, exist_ok=True)
    shutil.copy2(input_path, output / "input" / input_path.name)
    config_path = output / "config" / "project.yaml"
    save_yaml(config, config_path)
    print(f"项目已初始化：{config_path}")
    return config_path


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Safe, resumable Python + GROMACS MD workflow")
    root.add_argument("--verbose", action="store_true")
    sub = root.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="recognize components and create project YAML")
    init.add_argument("--input", "-i")
    init.add_argument("--output", "-o", default="md_project")
    init.add_argument("--name")
    init.add_argument(
        "--workflow-template",
        choices=[item["id"] for item in available_workflow_templates()],
        default="standard_md",
        help="reviewed MD template; standard_md is the reliable 3x100 ns default",
    )
    init.add_argument("--system-type", choices=SYSTEM_TYPES)
    init.add_argument("--buffer", choices=BUFFER_NAMES)
    init.add_argument("--buffer-mM", type=float)
    init.add_argument("--explicit-buffer", action="store_true")
    init.add_argument("--bulk-salt", choices=["NaCl", "KCl"])
    init.add_argument("--bulk-salt-mM", type=float)
    init.add_argument(
        "--no-external-salt", "--no-bulk-salt", dest="no_external_salt", action="store_true",
        help="disable bulk NaCl/KCl and all additional solution salts while preserving neutralization",
    )
    init.add_argument("--no-neutralize", action="store_true")
    init.add_argument("--components", help="protein ID/index and optional ligand, comma-separated")
    init.add_argument("--protein-only", action="store_true", help="non-interactive mode: do not auto-select a ligand")
    init.add_argument("--non-interactive", action="store_true")
    init.add_argument("--yes", action="store_true")
    init.add_argument("--ligand-method", choices=["import", "acpype"])
    init.add_argument("--ligand-itp")
    init.add_argument("--ligand-gro")
    init.add_argument("--ligand-prm")
    init.add_argument("--ligand-forcefield-family", choices=["amber", "charmm", "opls", "gromos"])
    init.add_argument("--primary-ligand", help="selected component ID used as the final analysis ligand")
    init.add_argument(
        "--allow-multiple-ligands", action="store_true",
        help="allow several small molecules in one MD system (real multi-ligand complexes only)",
    )
    init.add_argument("--solution-category", choices=["ion", "organic-solvent"])
    init.add_argument("--solution-component")
    init.add_argument("--solution-amount", type=float)
    init.add_argument("--solution-unit", choices=["% v/v", "% w/w", "mol%"])
    init.add_argument("--solvent-parameterization", choices=["import", "acpype"], default="import",
                      help="solution molecule parameters: import reviewed ITP/GRO, or auto GAFF2 via ACPYPE (AMBER)")
    init.add_argument("--solvent-smiles", help="SMILES for automatic GAFF2 solvent parameterization (presets built in)")
    init.add_argument("--solvent-itp")
    init.add_argument("--solvent-gro")
    init.add_argument("--solvent-prm")
    init.add_argument("--solvent-forcefield-family", choices=["amber", "charmm", "opls", "gromos"])
    init.add_argument("--molecular-ion-charge", type=int)
    init.add_argument("--counterion")
    init.add_argument("--counterion-charge", type=int)
    init.add_argument("--solvent-molar-mass", type=float)
    init.add_argument("--solvent-density", type=float)
    sub.add_parser("templates", help="list reviewed workflow templates")
    capabilities = sub.add_parser(
        "capabilities", help="report semantic AutoGMX execution capabilities without running a workflow",
    )
    capabilities.add_argument("--config", "-c")
    capabilities.add_argument("--json", action="store_true")
    worker = sub.add_parser(
        "worker", help="run the authoritative AutoGMX worker on a compute node",
    )
    worker.add_argument("--config", "-c", required=True)
    worker.add_argument("--execution-id", required=True)
    worker.add_argument("--stage", default="worker")
    worker.add_argument("--resume", action="store_true")
    export = sub.add_parser(
        "export-linux",
        help="export a thin Linux/HPC execution bundle without running scientific work",
    )
    export.add_argument("--config", "-c", required=True)
    export.add_argument(
        "--output", "-o", required=True,
        help="destination .tar.gz archive (existing archives are never overwritten)",
    )
    export.add_argument(
        "--server-profile",
        help="optional execution-only server_profile.yaml; scientific overrides are blocked",
    )
    for name in ("validate", "heme", "parameterize", "prepare", "run", "benchmark", "analyze", "report", "resume", "status"):
        command = sub.add_parser(name)
        command.add_argument("--config", "-c", required=True)
        if name in {"run", "resume"}:
            command.add_argument(
                "--from", dest="from_stage",
                choices=["em", "heating", "nvt", "npt", "md"],
            )
            command.add_argument(
                "--to", dest="to_stage",
                choices=["em", "heating", "nvt", "npt", "md"],
            )
        if name in {"analyze", "resume"}:
            command.add_argument("--skip-free-energy", action="store_true")
        if name in {"validate", "prepare", "run", "analyze", "resume"}:
            command.add_argument(
                "--force-recheck", action="store_true",
                help="ignore unchanged validation records and probe the environment again",
            )
        if name == "heme":
            command.add_argument(
                "--phase", choices=["preflight", "post-system"], default="preflight",
            )
            command.add_argument("--force-recheck", action="store_true")
        if name == "benchmark":
            command.add_argument("--steps", type=int, help="short-run steps per candidate")
            command.add_argument("--force", action="store_true", help="ignore a matching cached benchmark")
    return root


def _report_failure(args: argparse.Namespace, exc: Exception) -> None:
    """Print a categorized diagnosis and, if possible, write reports/error_report.md."""
    from workflow.diagnostics import diagnose, write_error_report
    remediation = str(getattr(exc, "remediation", "") or "").strip()
    full_message = str(exc)
    if remediation:
        full_message += "\n恢复建议：" + remediation
    print("\n[AutoGMX 诊断] 运行失败，可能原因与修改建议：", file=sys.stderr)
    for item in diagnose(full_message):
        print(f"  - {item['cause']}\n      → {item['suggestion']}", file=sys.stderr)
    config_path = getattr(args, "config", None)
    if not config_path:
        return
    try:
        root = Path(config_path).expanduser().resolve().parent.parent
        report = write_error_report(
            root, stage=getattr(args, "command", "unknown"),
            error_type=type(exc).__name__, message=full_message,
            commands_log=root / "logs" / "commands.log",
            traceback_text="".join(traceback.format_exception(exc)),
        )
        settle_active_stages(
            root, "failed", detail=f"{type(exc).__name__}: {exc}",
        )
        print(f"  已写入错误报告：{report}", file=sys.stderr)
    except OSError:
        pass


def main(argv: list[str] | None = None, *, console: bool = False) -> int:
    from contextlib import ExitStack
    from workflow.project_lock import project_run_lock, ProjectBusyError
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        argv = ["init"]
    # Compatibility with: python md_workflow.py --input complex.pdb --output md_project
    if argv and argv[0].startswith("-") and any(item in argv for item in ("--input", "-i")):
        argv.insert(0, "init")
    args = parser().parse_args(argv)
    workflow_root: Path | None = None
    run_locks = ExitStack()
    console_session = None
    exit_code = 2
    admitted = False
    try:
        if args.command == "init":
            setup_logging(verbose=args.verbose)
            init_project(args)
            return 0
        if args.command == "templates":
            print(json.dumps(available_workflow_templates(), indent=2, ensure_ascii=False))
            return 0
        if args.command == "capabilities":
            capability_names = [
                "portable_bundle_v2", "checkpoint_resume", "gromacs", "python>=3.10",
                "worker_v0617", "readonly_preflight", "job_spec_v1", "execution_snapshot_v1",
                "slurm_backend",
            ]
            if args.config:
                try:
                    capability_config = load_yaml(Path(args.config).expanduser().resolve())
                except Exception:
                    capability_config = {}
                heme = capability_config.get("heme", {}) if isinstance(capability_config, dict) else {}
                centers = heme.get("centers", {}) if isinstance(heme, dict) else {}
                routes = {str(item.get("route")).lower() for item in centers.values() if isinstance(item, dict)} if isinstance(centers, dict) else set()
                if heme.get("enabled") or centers:
                    capability_names.append("heme_coordination_v0617")
                if "mcpb" in routes:
                    capability_names.extend(["mcpb_route", "ambertools"])
                if "qmmm" in routes:
                    capability_names.append("qmmm_route")
            payload = {"schema_version": 1, "autogmx_version": __version__, "capabilities": sorted(set(capability_names))}
            print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else "\n".join(payload["capabilities"]))
            return 0
        if args.command == "export-linux":
            from server.portable_bundle import BundleError, export_execution_bundle

            profile = load_yaml(Path(args.server_profile).expanduser().resolve()) if args.server_profile else None
            result = export_execution_bundle(
                Path(args.config), Path(args.output), profile, mode="new-run",
            )
            print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False, default=str))
            return 0
        if args.command == "worker":
            # The compute node owns this worker process.  It reuses the
            # existing project lock/checkpoint/runtime implementation instead
            # of introducing a bundle-specific workflow state machine.
            from workflow.project_lock import project_run_lock
            worker_config_path = Path(args.config).resolve()
            worker_config = load_config(worker_config_path, validation_scope="full")
            worker_root = Path(worker_config["project"]["output_directory"])
            authority_root, _authority = _admit_worker(
                worker_config_path, worker_config, str(args.execution_id),
                stage=str(args.stage), resume=bool(args.resume),
            )
            from server.execution import transition_worker_execution
            transition_worker_execution(authority_root, str(args.execution_id), "RUNNING")
            try:
                with project_run_lock(
                    worker_root, worker_config_path, clear_stop=True, check_restart=True,
                    execution_id=str(args.execution_id),
                    execution_project_id=str(_authority["project_id"]),
                ):
                    setup_logging(worker_root / "logs" / "workflow.log", args.verbose)
                    if args.stage in {"validate", "preflight"}:
                        print(json.dumps(validate_project(worker_config), indent=2, ensure_ascii=False))
                    elif args.resume:
                        prepare_project(worker_config)
                        _bind_worker_workflow(worker_root, _authority, str(args.execution_id))
                        run_project(worker_config, None, None)
                        analyze(worker_config)
                        _complete_worker_workflow(worker_root, str(args.execution_id))
                        print("AutoGMX worker resumed stage set: " + str(args.stage))
                    else:
                        prepare_project(worker_config)
                        _bind_worker_workflow(worker_root, _authority, str(args.execution_id))
                        run_project(worker_config, None, None)
                        analyze(worker_config)
                        _complete_worker_workflow(worker_root, str(args.execution_id))
                        print("AutoGMX worker completed stage set: " + str(args.stage))
            except BaseException:
                transition_worker_execution(authority_root, str(args.execution_id), "FAILED")
                raise
            transition_worker_execution(authority_root, str(args.execution_id), "COMPLETED")
            return 0
        if args.command == 'status':
            from app.console import resolve_console_project, read_console_status
            print(json.dumps(read_console_status(resolve_console_project(Path(args.config))),
                             indent=2, ensure_ascii=False))
            return 0
        config = load_config(
            Path(args.config),
            validation_scope="topology" if args.command == "parameterize" else "full",
        )
        workflow_root = Path(config["project"]["output_directory"])
        run_locks.enter_context(project_run_lock(workflow_root, Path(args.config),
                                                clear_stop=True, check_restart=True))
        admitted = True
        # project_run_lock performs fail-closed parent-crash reconciliation
        # while it owns the project admission locks, before this generation is
        # published.  Do not settle stale stages here: at this point they could
        # belong to a newly admitted run rather than the crashed generation.
        log_file = workflow_root / "logs" / "workflow.log"
        setup_logging(log_file, args.verbose)
        if console:
            from workflow.console_session import ConsoleSession
            console_session = ConsoleSession(workflow_root, args.config, args.command)
            console_session.start()
        if args.command == "validate":
            print(json.dumps(
                validate_project(config, force=args.force_recheck), indent=2, ensure_ascii=False,
            ))
        elif args.command == "heme":
            print(json.dumps(
                prepare_heme_routes(
                    config, phase=args.phase, force=args.force_recheck,
                ),
                indent=2, ensure_ascii=False,
            ))
        elif args.command == "parameterize":
            print(json.dumps(parameterize_project(config), indent=2, ensure_ascii=False))
        elif args.command == "prepare":
            print(json.dumps(
                prepare_project(config, force_checks=args.force_recheck), indent=2, ensure_ascii=False,
            ))
        elif args.command == "run":
            print(json.dumps(
                run_project(
                    config, args.from_stage, args.to_stage,
                    force_checks=args.force_recheck,
                ),
                indent=2, ensure_ascii=False,
            ))
        elif args.command == "benchmark":
            print(json.dumps(
                benchmark_project(config, steps=args.steps, force=args.force),
                indent=2, ensure_ascii=False,
            ))
        elif args.command == "analyze":
            print(json.dumps(
                analyze(
                    config, skip_free_energy=args.skip_free_energy,
                    force_checks=args.force_recheck,
                ),
                indent=2, ensure_ascii=False,
            ))
        elif args.command == "report":
            print("\n".join(str(path) for path in report(config)))
        elif args.command == "resume":
            prepare_project(config, force_checks=args.force_recheck)
            run_project(config, args.from_stage, args.to_stage)
            if args.to_stage in {None, "md"}:
                analyze(config, skip_free_energy=args.skip_free_energy)
                print("\n".join(str(path) for path in report(config)))
            else:
                print(json.dumps(status(config), indent=2, ensure_ascii=False))
        exit_code = 0
        return 0
    except ProjectBusyError as exc:
        print(f'[AutoGMX] {exc}', file=sys.stderr)
        return 2
    except WorkflowCancelled as exc:
        exit_code = 130
        logging.getLogger("autogmx").warning("%s", exc)
        if workflow_root is not None:
            settle_active_stages(workflow_root, "paused", detail=str(exc))
        print(f"\n[AutoGMX] {exc}", file=sys.stderr)
        return 130
    except (WorkflowError, OSError, ValueError) as exc:
        if admitted:
            logging.getLogger("autogmx").error("%s", exc)
            _report_failure(args, exc)
        else:
            print(f'[AutoGMX] 未启动任务：{exc}', file=sys.stderr)
        return 2
    except Exception as exc:
        if admitted:
            logging.getLogger("autogmx").exception("Unexpected AutoGMX failure")
            _report_failure(args, exc)
        else:
            print(f'[AutoGMX] 未启动任务：{exc}', file=sys.stderr)
        return 2
    finally:
        try:
            if console_session is not None:
                console_session.finish(exit_code)
        finally:
            run_locks.close()


if __name__ == "__main__":
    raise SystemExit(main())
