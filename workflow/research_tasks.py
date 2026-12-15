"""Compile selected research methods and execute a typed, isolated workflow."""

from __future__ import annotations

from contextlib import nullcontext
import json
import os
import math
import re
import shutil
import tempfile
from uuid import uuid4
from pathlib import Path, PurePosixPath
from typing import Callable, Collection, Mapping

from analysis.provenance import hash_file_sha256

from .control import stop_request_path
from .errors import DependencyError, ValidationError, WorkflowCancelled, WorkflowError
from .research_methods import METHODS, DataType
from .runner import CommandRunner
from .state_machine.engine import ExecutionResult, WorkflowBlocked, WorkflowEngine
from .state_machine.fingerprint import stable_hash
from .state_machine.schema import NodeDefinition, NodeStatus, WorkflowDefinition
from .state_machine.store import _file_lock, _write_text_atomic
from version import VERSION


_TASK_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_RESERVED_ID = re.compile(r"(?i)CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]")
_VERSION = 1


def _path(raw: object, base: Path) -> Path:
    if not isinstance(raw, str) or not raw.strip() or any(char in raw for char in "\0\r\n"):
        raise ValidationError("输入必须是单行文件路径。")
    candidate = Path(raw).expanduser()
    return (base / candidate).resolve()


def _plan_file(raw, base, suffixes):
    if isinstance(raw, str) and raw.startswith("wsl:/"):
        if raw.startswith("wsl://") or any(char in raw for char in "\0\r\n"):
            raise ValidationError("WSL 路径需要 wsl:/ 前缀与单行 Linux 路径。")
        path = PurePosixPath(raw[4:])
        binding = f"wsl:{path}"
    else:
        path = _path(raw, base)
        binding = str(path)
    if path.suffix.lower() not in suffixes:
        raise ValidationError(f"文件类型须为 {', '.join(suffixes)}。")
    return binding


def _native_file(raw):
    if raw.startswith("wsl:"):
        raise DependencyError("任务包含 WSL 文件路径，请选择 WSL 执行环境。")
    return checked_file(Path(raw))


def compile_plan(raw: object, base: Path, *, draft: bool = False,
                 required_tasks: Collection[str] | None = None) -> WorkflowDefinition:
    """Validate typed task edges. Drafts defer required input and method checks until execution."""
    if (not isinstance(raw, dict) or set(raw) != {"schema_version", "tasks"}
            or type(raw["schema_version"]) is not int or raw["schema_version"] != _VERSION):
        raise ValidationError("需要 schema_version=1 且包含 tasks 的科研工作流。")
    rows = raw["tasks"]
    if not isinstance(rows, list) or not rows:
        raise ValidationError("请添加至少一个任务。")
    methods = {}
    used_ids = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) - {"id", "method", "inputs", "parameters"}:
            raise ValidationError("任务只支持 id、method、inputs、parameters。")
        task_id = row.get("id")
        method_id = row.get("method")
        if (not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id)
                or _RESERVED_ID.fullmatch(task_id) or task_id.casefold() in used_ids):
            raise ValidationError(f"无效或重复的任务 ID {task_id!r}。")
        used_ids.add(task_id.casefold())
        if not isinstance(method_id, str) or method_id not in METHODS:
            raise ValidationError(f"方法 {method_id!r} 未注册可执行后端。")
        methods[task_id] = METHODS[method_id]
    nodes = []
    for row in rows:
        task_id = row["id"]
        method = methods[task_id]
        sources, parameters = row.get("inputs", {}), row.get("parameters", {})
        if not isinstance(sources, dict) or sources.keys() - method.inputs.keys() or not isinstance(parameters, dict):
            raise ValidationError(f"{task_id} 的输入端口或参数字典无效。")
        inputs, dependencies = {}, []
        missing = []
        for role, spec in method.inputs.items():
            if role not in sources:
                if spec.required:
                    missing.append(f"{role}（{spec.label}）")
                continue
            source = sources[role]
            if isinstance(source, dict):
                producer = source.get("task")
                if set(source) != {"task"} or not isinstance(producer, str) or producer not in methods:
                    raise ValidationError(f"{task_id}.{role} 的任务引用无效。")
                output = methods[producer].output
                if not spec.accepts_output(output):
                    raise ValidationError(f"{task_id}.{role} 需要 {spec.kind.value}，{producer} 的输出类型不同。")
                inputs[role] = source.copy()
                if producer not in dependencies:
                    dependencies.append(producer)
            else:
                try:
                    inputs[role] = _plan_file(source, base, spec.binding_suffixes)
                except ValidationError as exc:
                    raise ValidationError(f"{task_id}.{role} · {exc}") from exc
        if draft:
            if parameters.keys() - method.parameters.keys():
                raise ValidationError(f"{task_id} 包含未注册参数。")
            effective = {key: method.parameters[key].validate(key, value) for key, value in parameters.items()}
            nodes.append(NodeDefinition(task_id, method.id, method.label, tuple(dependencies),
                                        {"inputs": inputs, "parameters": effective}))
            continue
        try:
            if missing:
                raise ValidationError(f"{task_id} 缺少 {missing[0]}。")
            effective = method.normalize(parameters)
            if "cvs" in effective:
                from .research_plumed import validate_metad_cvs

                validate_metad_cvs(effective["cvs"], method.id)
            if method.id in {"bar", "mbar", "ti"} and len(inputs) != 1:
                raise ValidationError(f"{task_id} 需要选择已有 CSV 或已登记 FEP 结果之一。")
            if method.id in {"fep_sampling", "h_remd", "abfe_decouple"} and len({"topology", "hybrid", "boresch"} & inputs.keys()) != 1:
                raise ValidationError(f"{task_id} 需要一份直接输入或已登记拓扑。")
            if method.id in {"fep_sampling", "h_remd", "abfe_decouple"} and "hybrid" not in inputs and not {"structure", "index"} <= inputs.keys():
                raise ValidationError(f"{task_id} 需要起始坐标和原子组索引。")
            if method.id in {"exchange_report", "exchange_demux", "hamiltonian_overlap"} and len(inputs) != 1:
                raise ValidationError(f"{task_id} 需要且仅需要一种真实副本交换结果。")
            if method.id == "weighted_ensemble_recycle":
                if len({"structure", "source_ensemble"} & inputs.keys()) != 1:
                    raise ValidationError(f"{task_id} 需要一个单源 GRO 或一个源构象集合。")
                if effective["native_target_stop"] and effective["recycling_detection"] != "observed":
                    raise ValidationError(f"{task_id} 的 PLUMED 停机仅用于 observed 段内检测。")
                if "source_ensemble" in inputs and not effective["source_bounds_nm"]:
                    raise ValidationError(f"{task_id} 使用源构象集合时需要填写源态区间。")
            if method.id == "sampling_conformation" and len(inputs) != 1:
                raise ValidationError(f"{task_id} 需要且仅需要一种已登记采样结果。")
            if method.id == "product_release" and inputs.keys() not in (
                {"reaction"}, {"entry", "structure", "topology", "index", "mdp"},
            ):
                raise ValidationError(f"{task_id} 请选择反应产物态结果，或填写全部五项手动输入。")
            if method.id == "reaction_product" and ({"qmmm", "reaction_start", "reaction_end", "reaction_log"} & inputs.keys()) not in (
                {"qmmm"}, {"reaction_start", "reaction_end", "reaction_log"},
            ):
                raise ValidationError(f"{task_id} 请选择一个 QM/MM 结果，或填写完整的外部反应起点、终点和日志。")
            if method.id == "fes_conformation" and len({"sampling", "exchange_sampling"} & inputs.keys()) != 1:
                raise ValidationError(f"{task_id} 需要选择一种 FES 的原始采样结果。")
            if (method.id in {"path_metad", "path_umbrella", "adaptive_path_metad"}
                    and len({"path", "references"} & set(inputs)) != 1):
                raise ValidationError(f"{task_id} 需要一个来源：已登记的路径参考清单或多帧 PDB。")
            if method.id == "tmd":
                from .research_target_state import validate_tmd_targets

                validate_tmd_targets(effective)
            if method.id == "umbrella":
                windows = effective["windows"]
                if not 1 <= len(windows) <= 250:
                    raise ValidationError("伞形采样需要 1–250 个窗口。计算 PMF 时须提供至少两个窗口。")
                workers = min(effective["parallel_windows"], len(windows))
                if workers > 1 and effective["gpu"]:
                    raise ValidationError("多个伞形窗口并行仅支持 CPU；使用 GPU 时请将并行窗口数设为 1。")
                bound = []
                for window in windows:
                    if not isinstance(window, dict) or set(window) - {
                        "center_nm", "structure", "force_constant", "steps", "equilibration_steps",
                    }:
                        raise ValidationError("伞形窗口需要 center_nm，可覆盖起始结构、力常数和步数。")
                    center = window.get("center_nm")
                    try:
                        valid_center = type(center) in (int, float) and math.isfinite(center) and center >= 0
                    except OverflowError:
                        valid_center = False
                    if not valid_center:
                        raise ValidationError("center_nm 必须是有限的非负距离。")
                    entry = {"center_nm": center}
                    if "structure" in window:
                        entry["structure"] = _plan_file(window["structure"], base, (".gro", ".pdb"))
                    elif "path" not in inputs:
                        raise ValidationError("每个窗口需要 structure，或提供可提取窗口的 SMD 路径。")
                    for key in ("force_constant", "steps", "equilibration_steps"):
                        entry[key] = method.parameters[key].validate(key, window.get(key, effective[key]))
                    bound.append(entry)
                if len({row["center_nm"] for row in bound}) != len(bound):
                    raise ValidationError("每个窗口中心必须唯一。")
                effective["windows"] = sorted(bound, key=lambda item: item["center_nm"])
        except ValidationError:
            if required_tasks is None or task_id in required_tasks:
                raise
            nodes.append(NodeDefinition(task_id, method.id, method.label, tuple(dependencies),
                                        {"inputs": inputs, "parameters": parameters},
                                        metadata={"research_incomplete": True}))
            continue
        nodes.append(NodeDefinition(task_id, method.id, method.label, tuple(dependencies),
                                    {"inputs": inputs, "parameters": effective},
                                    metadata={"capability_scope": [task_id]}))
    try:
        return WorkflowDefinition("advanced-research", "advanced-research", _VERSION, tuple(nodes),
                                  metadata={"research_draft": True} if draft else {})
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


def checked_file(path: Path) -> Path:
    if not path.is_file() or path.stat().st_size <= 0:
        raise ValidationError(f"输入文件不存在或为空 {path}")
    return path


def read_bundle(path: Path, kind: DataType | tuple[DataType, ...]) -> tuple[dict, dict[str, Path]]:
    try:
        data = json.loads(checked_file(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValidationError(f"无法读取结果清单 {path}") from exc
    allowed = (kind.value,) if isinstance(kind, DataType) else tuple(value.value for value in kind)
    if not isinstance(data, dict) or data.get("schema_version") != _VERSION or data.get("type") not in allowed:
        raise ValidationError(f"{path} 未声明兼容的数据类型 {' / '.join(allowed)}。")
    entries = data.get("files")
    if not isinstance(data.get("metadata"), dict):
        raise ValidationError(f"结果清单缺少来源元数据 {path}")
    if not isinstance(entries, dict) or not entries:
        raise ValidationError(f"结果清单缺少文件条目 {path}")
    files = {}
    for role, row in entries.items():
        if not isinstance(row, dict) or set(row) != {"path", "sha256"}:
            raise ValidationError(f"清单条目 {role} 必须包含路径和 SHA-256。")
        source = checked_file(_path(row["path"], path.parent))
        if hash_file_sha256(source) != row["sha256"]:
            raise ValidationError(f"文件签名与结果清单不一致 {source}")
        files[role] = source
    return data, files


def write_bundle(path: Path, kind: DataType, files: Mapping[str, Path], metadata: Mapping) -> Path:
    rows = {role: {"path": checked_file(file).relative_to(path.parent).as_posix(),
                   "sha256": hash_file_sha256(file)} for role, file in files.items()}
    payload = {"schema_version": _VERSION, "type": kind.value, "files": rows, "metadata": dict(metadata)}
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)
    return path


def read_conformation(path: Path, suffixes: tuple[str, ...]) -> Path:
    """Resolve the verified coordinate artifact from a research structure bundle."""
    _, files = read_bundle(path, DataType.STRUCTURE)
    structure = files.get("structure")
    if structure is None or structure.suffix.casefold() not in suffixes:
        raise ValidationError(f"构象清单缺少兼容坐标（{', '.join(suffixes)}）。")
    return structure


def import_window_catalog(path: Path, rows: list[tuple[Path, Path]]) -> Path:
    """Bind explicitly paired existing harmonic-window files without rerunning them."""
    if not 2 <= len(rows) <= 250:
        raise ValidationError("导入窗口需要 2–250 对 TPR 和拉伸坐标。")
    entries, windows = {}, []
    seen_tpr, seen_pullx = set(), set()
    for index, row in enumerate(rows, 1):
        tpr, pullx = (checked_file(file.expanduser().resolve()) for file in row)
        if tpr.suffix.lower() != ".tpr" or pullx.suffix.lower() != ".xvg":
            raise ValidationError("每个窗口依次选择 TPR 和 pullx XVG。")
        if tpr in seen_tpr or pullx in seen_pullx:
            raise ValidationError("每个窗口必须有独立 TPR 与拉伸坐标。")
        if path.resolve() in (tpr, pullx):
            raise ValidationError("清单路径不能与输入文件相同。")
        seen_tpr.add(tpr)
        seen_pullx.add(pullx)
        roles = {"tpr": f"window-{index}/tpr", "pullx": f"window-{index}/pullx"}
        windows.append(roles)
        for key, source in (("tpr", tpr), ("pullx", pullx)):
            try:
                relation = Path(os.path.relpath(source, path.resolve().parent)).as_posix()
            except ValueError:
                relation = str(source)
            entries[roles[key]] = {"path": relation, "sha256": hash_file_sha256(source)}
    payload = {"schema_version": _VERSION, "type": DataType.WINDOWS.value, "files": entries,
               "metadata": {"method": "import", "paired_same_system_reviewed": True, "windows": windows}}
    _write_text_atomic(path, json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    return path


def _input_state(node: NodeDefinition) -> dict:
    hashes = {}
    for role, source in node.params["inputs"].items():
        if isinstance(source, str):
            path = _native_file(source)
            spec = METHODS[node.kind].inputs[role]
            hashes[role] = hash_file_sha256(path)
            if path.suffix.lower() == ".json":
                if spec.accepts_conformation:
                    read_conformation(path, spec.suffixes)
                else:
                    read_bundle(path, spec.kind)
    if METHODS[node.kind].endpoint and "executable" not in hashes:
        from analysis.free_energy import resolve_mmpbsa_binary
        discovered = Path(resolve_mmpbsa_binary({}))
        hashes["executable"] = hash_file_sha256(checked_file(discovered))
    if "plumed_kernel" in METHODS[node.kind].inputs and "plumed_kernel" not in hashes:
        kernel = os.environ.get("PLUMED_KERNEL")
        if kernel:
            hashes["plumed_kernel"] = hash_file_sha256(checked_file(Path(kernel)))
    for window in node.params["parameters"].get("windows", ()):
        if "structure" in window:
            hashes[window["structure"]] = hash_file_sha256(_native_file(window["structure"]))
    return hashes


def sampling_attempt(parent: Path, identity: dict) -> Path:
    """Reuse only an unfinished attempt with identical inputs and parameters."""
    marker = parent / "pending.json"
    digest = stable_hash(identity)
    try:
        previous = json.loads(marker.read_text(encoding="utf-8"))
        name = previous.get("attempt")
        if (previous.get("sha256") == digest and isinstance(name, str)
                and re.fullmatch(r"attempt-[A-Za-z0-9_]+", name)):
            attempt = parent / name
            if attempt.is_dir() and attempt.resolve().parent == parent:
                return attempt
    except (OSError, ValueError, AttributeError):
        pass
    attempt = Path(tempfile.mkdtemp(prefix="attempt-", dir=parent))
    _write_text_atomic(marker, json.dumps({"sha256": digest, "attempt": attempt.name}))
    return attempt


def _probe_command(command, binary: str, executable: str) -> None:
    # Help probes do not perform numerical work. Some Windows builds load
    # OpenBLAS at startup and otherwise allocate a thread pool per probe.
    result = command(
        [binary, executable, "-h"], allow_failure=True, timeout=30, echo_output=False,
        env={"OPENBLAS_NUM_THREADS": "1"},
    )
    if result.returncode:
        detail = (result.stderr.strip() or result.stdout.strip() or "无错误输出")[-600:]
        raise WorkflowBlocked(
            f"GROMACS {executable} 检测失败（退出码 {result.returncode}）：{detail}",
            "请检查运行环境和 logs/commands.log 中的原始错误。",
        )
    if not re.search(rf"\bgmx(?:_[a-z0-9]+)*\s+{re.escape(executable)}\b", result.stdout + "\n" + result.stderr, re.I):
        raise WorkflowBlocked(f"GROMACS 帮助信息未确认 {executable} 方法能力。", "请核对 GROMACS 版本和命令路径。")


def run_plan(
    definition: WorkflowDefinition, selected: Collection[str], root: Path, *, gmx: str,
    emit: Callable[[str], None] = print,
    stop_scope: str | None = None,
) -> dict[str, Path]:
    """Run selected nodes, with verified existing dependencies and no implicit MD."""
    if definition.metadata.get("research_draft"):
        raise ValidationError("请先完成草稿的输入与参数校验。")

    from analysis.research_analysis import run_endpoint, run_trajectory
    from analysis.research_binding import run_binding_cycle, run_rbfe_closure
    from analysis.research_bpmd import run_bpmd_score
    from analysis.research_estimators import run_pmf_plot, run_wham
    from analysis.research_exchange_energy import run_exchange_energy, run_hamiltonian_overlap
    from analysis.research_exchange_report import run_exchange_report
    from analysis.research_exchange_trajectories import run_exchange_demux
    from analysis.research_fes_plot import run_fes_plot
    from analysis.research_funnel import run_funnel_binding, run_funnel_pmf
    from analysis.research_infrequent import run_infrequent_statistics
    from analysis.research_kinetics import run_msm, run_tica, run_vamp
    from analysis.research_pocket_discovery import run_pocket_discovery
    from analysis.research_spatial import run_pocket_volume, run_tunnel
    from analysis.research_spatial_plot import render_spatial_result, render_structure
    from analysis.research_structure_compare import run_structure_compare
    from analysis.research_solvent_density import run_solvent_density
    from analysis.research_tpt import run_tpt
    from analysis.research_tunnel_series import run_tunnel_series
    from analysis.research_transport import fit_diffusion, run_msd, run_rdf
    from analysis.research_vibrations import run_nma, run_qha
    from analysis.research_water import run_water_residence
    from analysis.research_water_bridge import run_water_bridge
    from analysis.research_reweighting import (
        run_alchemical_bar_mbar, run_path_umbrella_mbar, run_reus_mbar, run_ti, run_umbrella_mbar,
    )
    from .research_awh import extract_awh, run_awh
    from .research_adaptive_path import freeze_adaptive_path
    from .research_bpmd import run_bpmd
    from .research_boresch import run_boresch_topology
    from .research_conformation import (
        run_cluster_conformation, run_fel_conformation, run_state_conformation, run_trajectory_frame, run_vina_conformation,
    )
    from .research_fes_conformation import run_fes_conformation
    from .research_sampling_conformation import run_sampling_conformation
    from .research_fep import run_fep
    from .research_hybrid_topology import run_hybrid_topology
    from .research_terminal_topology import run_terminal_topology
    from .research_infrequent import run_infrequent_metad
    from .research_metad_exchange import run_metad_exchange
    from .research_neb import run_potential_path
    from .research_path_metad import extract_tmd_path, interpolate_path
    from .research_path_umbrella import run_path_umbrella
    from .research_plumed import reconstruct_fes, run_plumed
    from .research_pulling import run_pulling
    from .research_reaction_path import run_product_release, run_substrate_entry
    from .research_reaction_product import run_reaction_product
    from .research_reaction_qmmm import prepare_reaction_qmmm, run_reaction_qmmm
    from .research_window_extend import run_umbrella_extend
    from .research_rest2 import run_rest2
    from .research_rare_events import estimate_weighted_arrivals, run_tps, run_weighted_ensemble
    from .research_we_flux import estimate_we_flux
    from .research_we_sources import build_we_source_ensemble
    from .research_swarm_string import run_swarm_string
    from .research_walkers import run_walkers
    from .research_remd import run_h_remd, run_reus, run_temperature_remd

    selected = set(selected)
    if not selected or selected - set(definition.topological_order()):
        raise ValidationError("请选择存在的任务 ID。")
    active = set(selected)
    for node_id in reversed(definition.topological_order()):
        if node_id in active:
            active.update(definition.node(node_id).depends_on)
    if any(definition.node(node_id).metadata.get("research_incomplete") for node_id in active):
        raise ValidationError("所选任务或其上游仍缺少有效的输入或参数。")
    needs_binary = any(METHODS[definition.node(node).kind].commands for node in selected)
    binary = shutil.which(gmx) if needs_binary and gmx else None
    binary = str(Path(binary).resolve()) if binary else ""
    binary_hash = hash_file_sha256(Path(binary)) if binary else None

    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    transport_lock = _file_lock(root / ".research-bridge.lock", timeout=0) if os.name == "nt" else nullcontext()
    with transport_lock, _file_lock(root / ".research.lock", timeout=0):
        engine = WorkflowEngine(root, definition)
        if (root / "config" / "project.yaml").exists() or (
            engine.store.state_path.exists()
            and engine.store.read_state().get("workflow_id") != definition.id
        ):
            raise ValidationError("输出目录属于另一个项目，请选择独立科研工作流目录。")
        runner = CommandRunner(root / "logs", resume=True,
                               stop_file=stop_request_path(root, stop_scope or f"research-{uuid4().hex}"))
        previous = engine.artifacts.read()["nodes"]
        scopes = {}
        preflight = {}
        for node in definition.nodes:
            method = METHODS[node.kind]
            saved_scope = previous.get(node.id, {}).get("metadata", {}).get("scope")
            try:
                if node.id in selected:
                    if method.commands and binary_hash is None:
                        raise DependencyError("找不到 GROMACS gmx。请选择本机可执行文件。")
                    scopes[node.id] = {
                        "inputs": _input_state(node),
                        "backend_sha256": binary_hash if method.commands else None,
                        "version": VERSION,
                    }
                elif saved_scope is not None:
                    scopes[node.id] = saved_scope
                    if node.id in active:
                        scopes[node.id] = {**saved_scope, "inputs": _input_state(node)}
            except (OSError, ValueError, WorkflowError) as exc:
                preflight[node.id] = exc
                scopes.pop(node.id, None)
        engine.initialize()
        engine.reconcile(scopes)
        router = {"smd": run_pulling, "umbrella": run_pulling, "umbrella_extend": run_umbrella_extend,
                  "substrate_entry": run_substrate_entry, "product_release": run_product_release,
                  "reaction_product": run_reaction_product,
                  "reaction_qmmm_input": prepare_reaction_qmmm, "reaction_qmmm": run_reaction_qmmm,
                  "wham": run_wham, "pmf_plot": run_pmf_plot,
                  **{key: run_trajectory for key in ("rmsd", "rmsf", "pca")},
                  "rdf": run_rdf, "msd": run_msd, "diffusion": fit_diffusion, "nma": run_nma, "qha": run_qha,
                  "pocket_volume": run_pocket_volume, "tunnel": run_tunnel,
                  "pocket_discovery": run_pocket_discovery, "tunnel_tracking": run_tunnel_series,
                  "water_residence": run_water_residence, "spatial_view": render_spatial_result,
                  "water_bridge": run_water_bridge, "solvent_density": run_solvent_density,
                  "structure_view": render_structure, "structure_compare": run_structure_compare,
                  **{key: run_endpoint for key in ("mmgbsa", "mmpbsa")},
                  "t_remd": run_temperature_remd, "h_remd": run_h_remd, "reus": run_reus,
                  "rest2": run_rest2,
                  "umbrella_mbar": run_umbrella_mbar, "reus_mbar": run_reus_mbar,
                  "hybrid_topology": run_hybrid_topology, "terminal_topology": run_terminal_topology,
                  "boresch_topology": run_boresch_topology,
                  "bar": run_alchemical_bar_mbar, "mbar": run_alchemical_bar_mbar, "ti": run_ti,
                  "metad_fes": reconstruct_fes, "exchange_metad_fes": reconstruct_fes,
                  "awh": run_awh, "awh_pmf": extract_awh,
                  "fep_sampling": run_fep, "tica": run_tica, "vamp": run_vamp, "msm": run_msm, "tpt": run_tpt,
                  "abfe_decouple": run_fep,
                  "abfe_cycle": run_binding_cycle, "rbfe_cycle": run_binding_cycle, "rbfe_closure": run_rbfe_closure,
                  "exchange_report": run_exchange_report, "exchange_demux": run_exchange_demux,
                  "exchange_energy": run_exchange_energy, "hamiltonian_overlap": run_hamiltonian_overlap,
                  "tmd_path": extract_tmd_path, "interpolate_path": interpolate_path,
                  "trajectory_frame": run_trajectory_frame, "sampling_conformation": run_sampling_conformation,
                  "cluster_conformation": run_cluster_conformation, "fel_conformation": run_fel_conformation,
                  "fes_conformation": run_fes_conformation, "state_conformation": run_state_conformation,
                  "vina_conformation": run_vina_conformation,
                  "mw_metad": run_walkers, "fes_plot": run_fes_plot,
                  "path_umbrella": run_path_umbrella, "path_umbrella_mbar": run_path_umbrella_mbar,
                  "freeze_adaptive_path": freeze_adaptive_path,
                  "neb": run_potential_path, "potential_string": run_potential_path,
                  "swarm_string": run_swarm_string,
                  "tps": run_tps, "weighted_ensemble": run_weighted_ensemble,
                  "we_source_ensemble": build_we_source_ensemble,
                  "weighted_ensemble_recycle": run_weighted_ensemble, "we_flux": estimate_we_flux,
                  "we_first_passage": estimate_weighted_arrivals,
                  "infrequent_metad": run_infrequent_metad, "infrequent_statistics": run_infrequent_statistics,
                  "bias_exchange_metad": run_metad_exchange, "parallel_tempering_metad": run_metad_exchange,
                  "bpmd": run_bpmd, "bpmd_score": run_bpmd_score,
                  "funnel_pmf": run_funnel_pmf, "funnel_binding": run_funnel_binding,
                  **{key: run_plumed for key in ("metad", "wt_metad", "tmd", "path_metad", "funnel_metad", "adaptive_path_metad")}}
        probed = {}
        produced = {}

        def verified_output(node_id: str) -> Path | None:
            status = engine.store.read_state()["nodes"][node_id]["status"]
            if status != NodeStatus.PASSED.value or not engine.artifacts.verify(node_id):
                return None
            record = engine.artifacts.read()["nodes"][node_id]
            result = Path(record["metadata"]["bundle"])
            try:
                read_bundle(result, METHODS[definition.node(node_id).kind].output)
            except ValidationError:
                return None
            return result

        def execute(context):
            node = context.node
            method = METHODS[node.kind]
            if scopes[node.id]["inputs"] != _input_state(node):
                raise ValidationError("计算输入在执行前发生变化，请重试。")
            sources = {}
            for role, source in node.params["inputs"].items():
                if isinstance(source, dict):
                    producer = source["task"]
                    bundle = verified_output(producer)
                    if bundle is None:
                        raise WorkflowBlocked(f"缺少 {producer} 的已验证结果。",
                                              "选择已有运行目录，导入结果清单，或明确选择运行上游任务。")
                    sources[role] = bundle
                else:
                    sources[role] = Path(source)
            parent = root / "tasks" / node.id
            parent.mkdir(parents=True, exist_ok=True)
            dependency_hashes = {role: hash_file_sha256(sources[role]) for role, value in
                                 node.params["inputs"].items() if isinstance(value, dict)}
            for role, path in sources.items():
                spec = method.inputs[role]
                if spec.accepts_conformation and path.suffix.casefold() == ".json":
                    sources[role] = read_conformation(path, spec.suffixes)
            explicit_rest2_ladder = method.id == "rest2" and node.params["parameters"]["scales"]
            if method.checkpoint_resume and not explicit_rest2_ladder:
                attempt = sampling_attempt(parent, {"node": node.to_dict(), "scope": scopes[node.id],
                                                    "dependency_bundles": dependency_hashes, "version": VERSION})
            else:
                attempt = Path(tempfile.mkdtemp(prefix="attempt-", dir=parent))

            def command(args, **kwargs):
                emit(" ".join(map(str, args)))
                cwd = kwargs.pop("cwd", attempt)
                echo = kwargs.pop("echo_output", True)
                callback = (lambda _channel, line: emit(line.rstrip())) if echo else None
                # Prevent each concurrent Windows GROMACS process from also
                # provisioning a machine-wide BLAS pool. Respect explicit tuning.
                if os.name == "nt" and str(args[0]) == binary and "OPENBLAS_NUM_THREADS" not in os.environ:
                    kwargs["env"] = {"OPENBLAS_NUM_THREADS": "1", **(kwargs.get("env") or {})}
                result = runner.run(args, cwd=cwd, on_output=callback, **kwargs)
                if not result.output_complete:
                    raise ValidationError("后端输出未完整收集。")
                return result

            command.runner = runner
            command.emit = emit
            for executable in method.commands:
                if executable not in probed:
                    _probe_command(command, binary, executable)
                    probed[executable] = True
            emit(f"运行 {node.id} · {method.label}")
            files, metadata = router[node.kind](method.id, sources, node.params["parameters"], attempt, binary, command)
            runner.raise_if_cancelled()
            if scopes[node.id]["inputs"] != _input_state(node):
                raise ValidationError("计算输入在运行期间发生变化，结果未登记。")
            bundle = write_bundle(attempt / "result.json", method.output, files, {
                "method": method.id, "parameters": node.params["parameters"],
                "inputs": {key: str(value) for key, value in sources.items()},
                "input_sha256": scopes[node.id]["inputs"],
                "input_bundle_sha256": dependency_hashes,
                "backend_sha256": scopes[node.id]["backend_sha256"],
                "calculation": "completed", "convergence": "not_assessed",
                "scientific_validation": "not_assessed",
                "implementation_validation": method.validation_status,
                **metadata,
            })
            emit(f"结果已写入 {bundle}")
            return ExecutionResult((bundle,), f"{method.label} 已完成",
                                   {"bundle": str(bundle), "scope": scopes[node.id]})

        engine.executors.update({key: execute for key in router})
        failures = {}
        for node_id in definition.topological_order():
            if node_id not in selected:
                continue
            runner.raise_if_cancelled()
            try:
                if node_id in preflight:
                    engine.store.transition(node_id, NodeStatus.BLOCKED, detail=str(preflight[node_id]), force=True)
                    raise preflight[node_id]
                for dep in definition.node(node_id).depends_on:
                    if verified_output(dep) is None:
                        detail = f"{node_id} 需要 {dep} 的已验证结果，请单独选择或导入上游结果。"
                        if dep in preflight:
                            detail += f" {preflight[dep]}"
                        engine.store.transition(node_id, NodeStatus.BLOCKED, detail=detail, force=True)
                        raise ValidationError(detail)
                saved = verified_output(node_id)
                if saved is not None:
                    emit(f"复用已验证结果 {saved}")
                    produced[node_id] = saved
                    continue
                status = engine.store.read_state()["nodes"][node_id]["status"]
                if status == NodeStatus.PASSED.value:
                    for descendant in definition.descendants((node_id,)) - {node_id}:
                        engine.store.transition(descendant, NodeStatus.STALE,
                                                detail="上游结果文件缺失或被修改", force=True)
                if status in {NodeStatus.PASSED.value, NodeStatus.PAUSED.value, NodeStatus.RUNNING.value,
                              NodeStatus.PAUSING.value, NodeStatus.CANCELLED.value, NodeStatus.SKIPPED.value}:
                    engine.store.transition(node_id, NodeStatus.STALE, detail="需要新一次计算", force=True)
                produced[node_id] = engine.run_node(node_id, refresh_all=False).outputs[0]
                (root / "tasks" / node_id / "pending.json").unlink(missing_ok=True)
            except WorkflowCancelled:
                raise
            except Exception as exc:
                failures[node_id] = exc
                emit(f"{node_id} · {exc}")
        if failures:
            if len(selected) == 1:
                raise next(iter(failures.values()))
            details = "\n".join(f"{node_id} · {exc}" for node_id, exc in failures.items())
            raise WorkflowError(f"已完成 {len(produced)} 项，失败或受阻 {len(failures)} 项。\n{details}")
        return produced
