"""Shared CV selection and checked PLUMED inputs for MetaD and RMSD steering."""

from __future__ import annotations

import math
import re
from pathlib import Path

from .errors import DependencyError, ValidationError
from .research_pulling import run_native_stage, validate_dynamics_mdp
from .system_builder import read_index_atom_groups


def finite_number(raw, name, *, positive=False):
    if type(raw) not in (int, float):
        raise ValidationError(f"{name} 需要有限数值。")
    try:
        value = float(raw)
    except OverflowError as exc:
        raise ValidationError(f"{name} 超出数值范围。") from exc
    if not math.isfinite(value) or (positive and value <= 0):
        raise ValidationError(f"{name} 需要有限{'正' if positive else ''}数值。")
    return value


def resolve_atom_selection(selection, groups, atom_count):
    atoms = groups.get(selection) if isinstance(selection, str) else selection
    if (not isinstance(atoms, list) or not atoms
            or any(type(atom) is not int or not 1 <= atom <= atom_count for atom in atoms)
            or len(atoms) != len(set(atoms))):
        raise ValidationError("原子选择须是非空 NDX 组或不重复的有效 1-based 原子编号。")
    return atoms


def _atom_list(atoms):
    return ",".join(str(atom) for atom in atoms)


def build_metadynamics(cvs, groups, atom_count, params, *, well_tempered):
    if not 1 <= len(cvs) <= 4:
        raise ValidationError("MetaD 支持 1–4 个 CV。")
    lines = ["UNITS LENGTH=nm ENERGY=kj/mol TIME=ps"]
    labels, widths, wall_biases, units = [], [], [], []
    for ordinal, row in enumerate(cvs, 1):
        label = f"cv{ordinal}"
        if not isinstance(row, dict) or set(row) - {"kind", "atoms", "groups", "sigma", "lower", "upper", "wall_kappa"}:
            raise ValidationError("CV 支持 kind、atoms 或 groups、sigma、lower、upper 和 wall_kappa。")
        kind = row.get("kind")
        if kind == "com_distance":
            selectors = row.get("groups")
            if not isinstance(selectors, list) or len(selectors) != 2 or "atoms" in row:
                raise ValidationError("COM 距离需要两个分离的原子选择。")
            group_a, group_b = (resolve_atom_selection(group, groups, atom_count) for group in selectors)
            if set(group_a).intersection(group_b):
                raise ValidationError("质心距离的两个选择不得共享原子。")
            lines.extend(f"{label}{letter}: COM ATOMS={_atom_list(values)}"
                         for letter, values in (("a", group_a), ("b", group_b)))
            lines.append(f"{label}: DISTANCE ATOMS={label}a,{label}b")
            unit = "nm"
        else:
            native = {"distance": ("DISTANCE", 2, "nm"), "angle": ("ANGLE", 3, "rad"),
                      "torsion": ("TORSION", 4, "rad")}
            if not isinstance(kind, str) or kind not in native or "groups" in row:
                raise ValidationError("CV 类型须是 distance、com_distance、angle 或 torsion。")
            action, count, unit = native[kind]
            atoms = resolve_atom_selection(row.get("atoms"), groups, atom_count)
            if len(atoms) != count:
                raise ValidationError(f"{kind} 需要 {count} 个原子。")
            lines.append(f"{label}: {action} ATOMS={_atom_list(atoms)}")
        labels.append(label)
        units.append(unit)
        widths.append(finite_number(row.get("sigma"), f"{label}.sigma ({unit})", positive=True))
        limits = {bound: finite_number(row[bound], f"{label}.{bound} ({unit})")
                  for bound in ("lower", "upper") if bound in row}
        if limits:
            if kind == "torsion":
                raise ValidationError("周期性扭转角需要专用边界定义，不能使用常规上下壁。")
            lower, upper = limits.get("lower"), limits.get("upper")
            if any(value < 0 or (unit == "rad" and value > math.pi) for value in limits.values()) or (
                lower is not None and upper is not None and upper <= lower
            ):
                raise ValidationError(f"{label} 的墙位置须匹配 CV 单位及定义域，且下壁小于上壁。")
            strength = finite_number(row.get("wall_kappa"), f"{label}.wall_kappa", positive=True)
            for bound, value in limits.items():
                name = f"{label}_{bound}"
                lines.append(f"{name}: {bound.upper()}_WALLS ARG={label} AT={value} KAPPA={strength} EXP=2 EPS=1")
                wall_biases.append(f"{name}.bias")
        elif "wall_kappa" in row:
            raise ValidationError("启用墙势力常数时必须指定下壁或上壁。")
    step_limit = params["steps"]
    if 2 * params["pace"] > step_limit:
        raise ValidationError("总步数至少应为 PACE 的两倍，以便沉积多个 Gaussian。")
    args = ",".join(labels)
    widths_string = ",".join(map(str, widths))
    meta = f"meta: METAD ARG={args} SIGMA={widths_string} HEIGHT={params['height_kj_mol']} PACE={params['pace']} FILE=HILLS"
    if well_tempered:
        meta += f" TEMP={params['temperature_K']} BIASFACTOR={params['bias_factor']}"
    lines.append(meta)
    written = [*labels, "meta.bias", *wall_biases]
    lines.append(f"PRINT ARG={','.join(written)} STRIDE={params['colvar_stride']} FILE=COLVAR")
    return "\n".join(lines) + "\n", units


def _plumed_table(path, min_rows=2):
    fields, count = None, 0
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("#! FIELDS "):
                current = line.split()[2:]
                if fields is not None and fields != current:
                    raise ValidationError(f"{path.name} 中出现冲突的 PLUMED 列定义。")
                fields = current
            elif line.strip() and not line.lstrip().startswith("#"):
                values = line.split()
                try:
                    valid = fields is not None and len(fields) == len(values) and all(
                        math.isfinite(float(x)) for x in values
                    )
                except ValueError:
                    valid = False
                if not valid:
                    raise ValidationError(f"{path.name} 包含无效的 PLUMED 数值行。")
                count += 1
    if fields is None or count < min_rows:
        raise ValidationError(f"{path.name} 至少需要 {min_rows} 条经验证的 PLUMED 数据。")
    return fields, count


def _target_reference(start, target, ndx, params, output):
    from MDAnalysis import Universe
    import numpy as np

    if not params["target_mapping_reviewed"]:
        raise ValidationError("请确认起始与目标结构的原子映射一一对应，选择的原子均已按周期边界拼合。")
    a, b = Universe(str(start)), Universe(str(target))
    if len(a.trajectory) != 1 or len(b.trajectory) != 1:
        raise ValidationError("起始和目标需要单帧构象。")
    if len(a.atoms) != len(b.atoms) or any(not np.array_equal(getattr(a.atoms, name), getattr(b.atoms, name))
                                           for name in ("names", "resnames", "resids")):
        raise ValidationError("目标需与起始结构拥有一致的完整原子顺序、原子名和残基映射。")
    groups = read_index_atom_groups(ndx)
    align = resolve_atom_selection(params["align_group"], groups, len(a.atoms))
    measure = resolve_atom_selection(params["measure_group"], groups, len(a.atoms))
    atoms = sorted(set(align) | set(measure))
    align_indices = np.asarray(align, dtype=int) - 1
    for coordinates in (a.atoms.positions, b.atoms.positions):
        if not np.isfinite(coordinates).all():
            raise ValidationError("参考体包含非有限坐标。")
        fit = coordinates[align_indices]
        if len(fit) < 3 or np.linalg.matrix_rank(fit - fit.mean(axis=0), tol=1e-5) < 2:
            raise ValidationError("最优旋转对齐需要至少三个非共线原子。")
    align, measure = set(align), set(measure)
    if max(atoms) > 99999:
        raise ValidationError("目标 RMSD 的 PDB 原子编号须不超过 99999。")
    with output.open("w", encoding="ascii") as handle:
        for index in atoms:
            atom = b.atoms[index - 1]
            xyz = [f"{float(value):8.3f}" for value in atom.position]
            if any(len(value) != 8 for value in xyz):
                raise ValidationError("目标坐标超出定宽 PDB 可表示范围。")
            handle.write(f"ATOM  {index:5d}  C   UNK A   1    {''.join(xyz)}"
                         f"{float(index in align):6.2f}{float(index in measure):6.2f}\n")
        handle.write("END\n")


def run_plumed(method, inputs, params, folder, gmx, command):
    probe = command([gmx, "--version"], timeout=30, echo_output=False)
    version = probe.stdout + "\n" + probe.stderr
    if not re.search(r"(?mi)^\s*plumed\s+support\s*:\s*(?:enabled|yes)\b", version):
        raise DependencyError("当前 GROMACS 构建未声明 PLUMED 支持。请选择已启用 PLUMED 的本机 GROMACS。")
    tmpi = re.search(r"(?mi)^\s*MPI\s+library:\s*thread_mpi\b", version) is not None
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    if max(params["stride"], params["colvar_stride"]) > params["steps"]:
        raise ValidationError("输出间隔不能超过采样步数。")
    colvar = folder / "COLVAR"
    plumed = folder / "plumed.dat"
    outputs = {"colvar": colvar}
    metadata = {"time_semantics": "biased_or_driven", "time_step_ps": dt}
    if method == "tmd":
        target = folder / "target-reference.pdb"
        _target_reference(inputs["structure"], inputs["target"], inputs["index"], params, target)
        steps, k = params["steps"], params["force_constant"]
        start, stop = params["initial_rmsd_nm"], params["target_rmsd_nm"]
        if stop >= start:
            raise ValidationError("TMD 终点 RMSD 需小于起始偏置中心。")
        text = ("UNITS LENGTH=nm ENERGY=kj/mol TIME=ps\n"
                "r: RMSD REFERENCE=target-reference.pdb TYPE=OPTIMAL NOPBC\n"
                f"pull: MOVINGRESTRAINT ARG=r STEP0=0 AT0={start} KAPPA0={k} STEP1={steps} AT1={stop} KAPPA1={k}\n"
                f"PRINT ARG=r,pull.bias,pull.work STRIDE={params['colvar_stride']} FILE=COLVAR\n")
        metadata.update({"interpretation": "Driven RMSD path. Target accessibility is not established.",
                         "target_rmsd_nm": stop})
    else:
        from MDAnalysis import Universe
        group_map = read_index_atom_groups(inputs["index"])
        atom_count = Universe(str(inputs["structure"])).atoms.n_atoms
        wt = method == "wt_metad"
        if wt:
            try:
                thermostat_targets = [float(value) for value in base["ref-t"].split()]
            except (KeyError, ValueError) as exc:
                raise ValidationError("WT-MetaD 需要明确的恒温 ref-t。") from exc
            mode = base["integrator"].casefold()
            if ((mode != "sd" and base.get("tcoupl", "").casefold() not in {"v-rescale", "nose-hoover"})
                    or set(base.get("annealing", "no").casefold().split()) != {"no"}
                    or not thermostat_targets or any(
                        not math.isclose(value, params["temperature_K"], abs_tol=0.01, rel_tol=0)
                        for value in thermostat_targets
                    )):
                raise ValidationError("WT-MetaD 温度必须与基础模拟的恒温系综一致。")
        text, units = build_metadynamics(params["cvs"], group_map, atom_count, params, well_tempered=wt)
        outputs["hills"] = folder / "HILLS"
        metadata.update({"cv_units": units, "well_tempered": wt,
                         "walls_applied": any("wall_kappa" in row for row in params["cvs"])})
    plumed.write_text(text, encoding="ascii")
    settings = {**base, "nsteps": params["steps"], "init-step": 0, "tinit": 0,
                "nstxout-compressed": params["stride"], "compressed-x-grps": ""}
    files = run_native_stage(folder, method, gmx, command, params, settings=settings, gro=inputs["structure"],
                             top=inputs["topology"], ndx=inputs["index"], plumed=plumed, extra_files=outputs,
                             resume=False, tmpi=tmpi)
    metadata["colvar_rows"] = _plumed_table(files["colvar"])[1]
    files["plumed_input"] = plumed
    if method == "tmd":
        files["target_reference"] = target
    else:
        metadata["deposited_hills"] = _plumed_table(files["hills"])[1]
    return files, metadata




def reconstruct_fes(_method, inputs, params, folder, _gmx, command):
    from shutil import copyfile

    from .research_methods import DataType
    from .research_tasks import read_bundle

    payload, files = read_bundle(inputs["sampling"], DataType.BIASED)
    source = payload["metadata"]
    if source.get("method") not in {"metad", "wt_metad"} or "hills" not in files:
        raise ValidationError("FES 需要来自标准或良调 MetaD 的 HILLS。")
    if source.get("walls_applied") is not False:
        raise ValidationError("该重构不处理额外墙势。")
    units = source.get("cv_units")
    if not isinstance(units, list) or len(units) not in (1, 2) or not all(unit in ("nm", "rad") for unit in units):
        raise ValidationError("当前 HILLS 重构需要带单位的 1–2 个 CV。")
    plumed = inputs["plumed"]
    hills = folder / "HILLS"
    copyfile(files["hills"], hills)
    header, _ = _plumed_table(hills)
    if not {"time", "height", "biasf"}.issubset(header):
        raise ValidationError("HILLS 缺少时间、Gaussian 高度或偏置因子字段。")
    output = folder / "fes.dat"
    command([str(plumed), "sum_hills", "--hills", hills.name, "--outfile", output.name,
             "--bin", ",".join([str(params["bins"])] * len(units)), "--mintozero"],
            cwd=folder, required_inputs=[plumed, hills], expected_outputs=[output])
    fields, rows = _plumed_table(output)
    if len(fields) < len(units) + 1 or "file.free" not in fields:
        raise ValidationError("未获得 PLUMED 的相对 FES 网格。")
    return {"fes": output, "hills": hills}, {
        "estimator": "plumed_sum_hills", "quantity": "relative_fes",
        "source_method": source["method"], "cv_units": units, "energy_unit": "kJ/mol", "grid_rows": rows,
        "interpretation": "The reconstructed surface requires an independent convergence assessment.",
    }
