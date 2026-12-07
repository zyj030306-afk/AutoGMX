"""Resolve a registered sampling trajectory and extract an exact full-system frame."""

from bisect import bisect_left, bisect_right
import math
import re

from .errors import ValidationError
from .research_conformation import extract_trajectory_gro
from .research_methods import EXCHANGE_SOURCES, SAMPLING_CONFORMATION_SOURCES
from .research_pulling import numeric_xvg
from .research_tasks import read_bundle


def sampling_method_matches(expected, method):
    if expected is None:
        return True
    if isinstance(expected, tuple):
        return method in expected
    return method == expected


def sampling_prefixes(source_key, files):
    """Map displayed one-based indices to the artifact roles used by each sampler."""
    if source_key in EXCHANGE_SOURCES:
        pattern, offset = r"(replica-(\d{3}))/trajectory", 1
    elif source_key in {"windows", "path_windows"}:
        pattern, offset = r"(window-(\d{3}))/trajectory", int(source_key == "path_windows")
    else:
        pattern, offset = r"(walker-(\d{3}))/trajectory", 1
    sources = {}
    for role in files:
        if match := re.fullmatch(pattern, role):
            prefix = f"{match[1]}/"
            if f"{prefix}tpr" in files:
                sources[int(match[2]) + offset] = prefix
    if source_key in {"smd", "awh", "biased", "substrate_entry", "reaction_qmmm"} and {"tpr", "trajectory"} <= files.keys():
        sources[1] = ""
    return sources


def _automatic_prefix(source_key, sources, metadata):
    if source_key == "rest2":
        scales = metadata.get("scales")
        if not isinstance(scales, list) or scales.count(1.0) != 1:
            raise ValidationError("REST2 清单没有唯一的未缩放槽。")
        return f"replica-{scales.index(1.0):03d}/"
    if len(sources) == 1:
        return next(iter(sources.values()))
    if source_key in {"temperature", "hamiltonian"}:
        role = metadata.get("target_trajectory")
        if isinstance(role, str) and role.endswith("/trajectory"):
            return role.removesuffix("trajectory")
    raise ValidationError("请指定来源的窗口、槽位或行者编号（从 1 开始）。")


def sampling_description(source_key, prefix, metadata):
    label = prefix.rstrip("/")
    fields = {}
    if prefix.startswith("replica-"):
        slot = int(label.removeprefix("replica-"))
        fields["slot_index"] = slot
        field, unit = {
            "temperature": ("temperatures_K", "K"),
            "rest2": ("scales", "λ"),
            "umbrella": ("centers_nm", "nm"),
        }.get(source_key, ("", ""))
        values = metadata.get(field)
        if isinstance(values, list) and slot < len(values) and type(values[slot]) in (int, float):
            fields[{"temperature": "temperature_K", "rest2": "rest2_scale", "umbrella": "center_nm"}[source_key]] = values[slot]
            label += f" · {unit}={values[slot]:g}" if unit == "λ" else f" · {values[slot]:g} {unit}"
    elif prefix.startswith("window-"):
        index = int(label.removeprefix("window-")) + int(source_key == "path_windows")
        fields["window_index"] = index
        windows = metadata.get("windows")
        if isinstance(windows, list) and 1 <= index <= len(windows) and isinstance(windows[index - 1], dict):
            center_key = "center_s" if source_key == "path_windows" else "center_nm"
            center = windows[index - 1].get(center_key)
            if type(center) in (int, float):
                fields[center_key] = center
                label += f" · s={center:g}" if source_key == "path_windows" else f" · {center:g} nm"
    elif prefix.startswith("walker-"):
        fields["walker_index"] = int(label.removeprefix("walker-"))
    return label, fields


def run_sampling_conformation(_method, inputs, params, folder, gmx, command):
    from analysis.research_exchange_trajectories import read_xtc_timestamps

    source_key, source = next(iter(inputs.items()))
    kind, method, _ = SAMPLING_CONFORMATION_SOURCES[source_key]
    manifest, files = read_bundle(source, kind)
    metadata = manifest["metadata"]
    if not sampling_method_matches(method, metadata.get("method")):
        raise ValidationError("采样来源与所选方法不一致。")
    sources = sampling_prefixes(source_key, files)
    index = params["source_index"]
    prefix = sources.get(index) if index else _automatic_prefix(source_key, sources, metadata)
    if prefix not in sources.values():
        raise ValidationError("指定采样来源缺少配对的 TPR 和轨迹。")
    role = f"{prefix}trajectory"
    tpr, trajectory = files[f"{prefix}tpr"], files[role]
    if tpr.suffix.casefold() != ".tpr" or trajectory.suffix.casefold() != ".xtc":
        raise ValidationError("已登记的采样构象需要同来源的 GROMACS TPR 和 XTC。")

    times, atom_count = read_xtc_timestamps(trajectory, command.runner.raise_if_cancelled)
    selection, tolerance = params["selection"], params["tolerance_ps"]
    if selection == "time":
        requested = params["time_ps"]
        left = bisect_left(times, requested - tolerance)
        right = bisect_right(times, requested + tolerance)
        if right - left != 1:
            raise ValidationError("给定时间和容差未唯一对应到一个采样帧。")
        frame = left + 1
    else:
        frame = params["frame_number"] if selection == "frame" else len(times)
    if frame > len(times):
        raise ValidationError(f"源轨迹只有 {len(times)} 帧。")
    label, fields = sampling_description(source_key, prefix, metadata)
    if source_key == "reaction_qmmm":
        energy_file = files.get("quantum_energy")
        if energy_file is None or metadata.get("chemistry_status") != "driven_qmmm_completed":
            raise ValidationError("QM/MM 结果缺少已核对的量子能量序列。")
        energy_rows = numeric_xvg(energy_file, columns=2)
        if len(energy_rows) != len(times) or any(
            not math.isclose(x, row[0], abs_tol=1e-5, rel_tol=1e-7) for x, row in zip(times, energy_rows)
        ):
            raise ValidationError("QM/MM 量子能量与轨迹时间不一致。")
        fields["quantum_energy_kj_mol"] = energy_rows[frame - 1][1]
        fields["source_quantum_energy_sha256"] = manifest["files"]["quantum_energy"]["sha256"]
    path = folder / "structure.gro"
    time, atoms = extract_trajectory_gro(
        gmx, command, path, tpr, trajectory, frame_number=frame,
        time_ps=times[frame - 1], tolerance_ps=max(tolerance, .001),
    )
    if len(atoms) != atom_count:
        raise ValidationError("提取构象的原子数与完整 XTC 不符。")
    return {"structure": path}, {
        "source_method": metadata.get("method"), "source_label": label,
        "source_index": next(number for number, item in sources.items() if item == prefix),
        "source_trajectory_role": role, "source_trajectory_sha256": manifest["files"][role]["sha256"],
        "frame_number": frame, "time_ps": time, "atom_count": atom_count,
        "time_semantics": metadata.get("time_semantics", "driven_nonequilibrium" if source_key == "reaction_qmmm" else None),
        **fields,
    }
