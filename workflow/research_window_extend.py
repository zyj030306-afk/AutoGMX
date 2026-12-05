"""Continue one static umbrella window from its verified production checkpoint."""

import math
from pathlib import Path
import re
from shutil import copyfile

from analysis.provenance import hash_file_sha256
from analysis.research_exchange_trajectories import read_xtc_timestamps

from .errors import ValidationError
from .research_conformation import extract_trajectory_gro
from .research_methods import DataType
from .research_pulling import numeric_xvg, read_mdp, uses_thread_mpi, write_mdp
from .research_tasks import read_bundle
from .state_machine.store import _write_text_atomic


_APPEND_ROLES = ("checkpoint", "log", "energy", "trajectory", "pullx", "pullf")


def _checkpoint_step(gmx, command, files, coordinate, dt):
    time, _ = extract_trajectory_gro(gmx, command, coordinate, files["tpr"], files["checkpoint"])
    with coordinate.open(encoding="utf-8") as handle:
        match = re.search(r"\bstep=\s*(\d+)", handle.readline())
    if match is None or not math.isclose(time, int(match[1]) * dt, abs_tol=1e-5):
        raise ValidationError("无法核对伞形窗口检查点的步数和时间。")
    return int(match[1])


def run_umbrella_extend(_method, inputs, params, folder, gmx, command):
    manifest, artifacts = read_bundle(inputs["windows"], DataType.WINDOWS)
    metadata = manifest["metadata"]
    if metadata.get("method") not in {"umbrella", "umbrella_extend"}:
        raise ValidationError("续算需要 AutoGMX 原生伞形窗口，且必须保留原始检查点和所有原生产文件。")
    if hash_file_sha256(Path(gmx)) != metadata.get("backend_sha256"):
        raise ValidationError("请使用生成原窗口时的同一 GROMACS 可执行文件续算。")
    index = params["window_index"]
    try:
        window = metadata["windows"][index - 1]
        prefix = f"window-{index:03d}/"
        source = {role: artifacts[prefix + role] for role in (*_APPEND_ROLES, "tpr", "mdp", "effective_mdp", "structure")}
        if window["tpr"] != prefix + "tpr" or window["pullx"] != prefix + "pullx":
            raise KeyError(prefix)
        names = [source[role].name for role in (*_APPEND_ROLES, "structure")]
        if len(set(names)) != len(names) or source["checkpoint"].suffix.casefold() != ".cpt":
            raise ValueError("窗口文件名")
        settings = read_mdp(source["effective_mdp"])
        dt = float(settings["dt"])
        start = int(settings["nsteps"])
        stride = int(settings["pull-nstxout"])
        if (not math.isfinite(dt) or dt <= 0 or not 0 < stride <= start or int(settings["init-step"]) != 0
                or float(settings["tinit"]) != 0 or settings["pull-coord1-type"].casefold() != "umbrella"
                or float(settings["pull-coord1-rate"]) != 0 or stride != int(settings["nstxout-compressed"])):
            raise ValueError("静态窗口参数")
    except (KeyError, IndexError, TypeError, AttributeError, ValueError) as exc:
        raise ValidationError(f"窗口 {index} 缺少可续算的配对产物或有效静态生产参数。") from exc
    stop = start + params["additional_steps"]
    if stop > 2**31 - 1 or stop // stride <= start // stride:
        raise ValidationError("总步数超出范围，或新增采样时间不足以保存一帧。")
    if _checkpoint_step(gmx, command, source, folder / "source-checkpoint.gro", dt) != start:
        raise ValidationError("源检查点必须对应已登记的生产采样末步。")
    source_x = numeric_xvg(source["pullx"], columns=2)
    source_f = numeric_xvg(source["pullf"], columns=2)
    times, atoms = read_xtc_timestamps(source["trajectory"], command.runner.raise_if_cancelled)
    if len(source_x) != start // stride + 1 or len(source_f) != len(source_x) or len(times) != len(source_x):
        raise ValidationError("源窗口的拉伸记录与 XTC 帧数和采样计划不一致。")

    local = folder / prefix.rstrip("/")
    local.mkdir(exist_ok=True)
    files = {role: local / source[role].name for role in (*_APPEND_ROLES, "structure")}
    files.update({"tpr": local / "extended.tpr", "mdp": local / "extended.mdp", "effective_mdp": local / "extended-effective.mdp"})
    write_mdp(files["mdp"], {**read_mdp(source["mdp"]), "nsteps": stop})
    write_mdp(files["effective_mdp"], {**settings, "nsteps": stop})
    command([gmx, "convert-tpr", "-s", str(source["tpr"]), "-nsteps", str(stop), "-o", files["tpr"].name],
            cwd=local, required_inputs=[source["tpr"]], expected_outputs=[files["tpr"]])

    staged = local / "checkpoint-copy.ready"
    if not staged.is_file():
        for role in _APPEND_ROLES:
            command.runner.raise_if_cancelled()
            copyfile(source[role], files[role])
            if hash_file_sha256(files[role]) != manifest["files"][prefix + role]["sha256"]:
                raise ValidationError(f"复制时源窗口的 {role} 校验值改变。")
        _write_text_atomic(staged, "verified\n")
    current = _checkpoint_step(gmx, command, files, local / "current-checkpoint.gro", dt)
    if not start <= current <= stop:
        raise ValidationError("续算目录中的检查点超出预期范围。")
    command.emit(f"窗口 {index} · 第 {current} 步继续至第 {stop} 步")
    if current < stop:
        thread_mpi = uses_thread_mpi(gmx, command)
        structure = files["structure"]
        command([gmx, "mdrun", "-s", files["tpr"].name, "-deffnm", structure.stem, "-c", structure.name,
                 "-cpi", files["checkpoint"].name, "-cpo", files["checkpoint"].name, "-append",
                 "-g", files["log"].name, "-e", files["energy"].name, "-x", files["trajectory"].name,
                 "-px", files["pullx"].name, "-pf", files["pullf"].name, *(["-ntmpi", "1"] if thread_mpi else []),
                 "-ntomp", str(params["threads"]), "-nb", "gpu" if params["gpu"] else "cpu",
                 "-pme", "cpu", "-bonded", "cpu", "-update", "cpu", "-cpt", str(params["checkpoint_minutes"])],
                cwd=local, required_inputs=[files["tpr"], files["checkpoint"]],
                expected_outputs=[files[role] for role in _APPEND_ROLES], checkpoint_paths=[files["checkpoint"]])
    if _checkpoint_step(gmx, command, files, files["structure"], dt) != stop:
        raise ValidationError("原生检查点未达到续算终点。")
    rows = [numeric_xvg(files[role], columns=2) for role in ("pullx", "pullf")]
    observed_times, atom_count = read_xtc_timestamps(files["trajectory"], command.runner.raise_if_cancelled)
    expected = stop // stride + 1
    if (not all(len(row) == expected for row in rows) or rows[0][:len(source_x)] != source_x
            or rows[1][:len(source_f)] != source_f or len(observed_times) != expected
            or observed_times[:len(times)] != times or atom_count != atoms):
        raise ValidationError("续算的采样帧数或历史记录与原窗口不一致。")
    outputs = {prefix + role: path for role, path in files.items()}
    windows = []
    for number, row in enumerate(metadata["windows"], 1):
        if number == index:
            windows.append(window)
            continue
        companion = folder / f"window-{number:03d}"
        companion.mkdir(exist_ok=True)
        new_row = row.copy()
        for role in ("tpr", "pullx"):
            command.runner.raise_if_cancelled()
            source_role = row[role]
            original = artifacts[source_role]
            destination = companion / original.name
            copyfile(original, destination)
            if hash_file_sha256(destination) != manifest["files"][source_role]["sha256"]:
                raise ValidationError(f"窗口 {number} 的 PMF 输入发生变化。")
            new_role = f"window-{number:03d}/{role}"
            outputs[new_role] = destination
            new_row[role] = new_role
        windows.append(new_row)
    return outputs, {
        "windows": windows,
        "source_window_index": index, "source_checkpoint_sha256": manifest["files"][prefix + "checkpoint"]["sha256"],
        "initial_steps": start, "total_steps": stop, "time_step_ps": dt, "time_semantics": "static_harmonic_windows",
    }
