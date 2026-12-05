"""Shared CV selection and checked PLUMED inputs for MetaD and RMSD steering."""

from __future__ import annotations

import math
import os
import re
from pathlib import Path

from analysis.provenance import hash_file_sha256

from .components import identify_components, parse_pdb_atoms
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


def image_ligand(align, ligand, anchor):
    if set(ligand).intersection(align) or anchor not in align:
        raise ValidationError("受体拟合组须与配体组分离，PBC 锚点须在拟合组内。")
    return [f"WHOLEMOLECULES ENTITY0={_atom_list(align)}",
            f"WRAPAROUND ATOMS={_atom_list(ligand)} AROUND={anchor} GROUPBY={len(ligand)}"]


METAD_CV_TYPES = {
    "distance": ("DISTANCE", 2, "nm"), "com_distance": ("DISTANCE", 2, "nm"),
    "angle": ("ANGLE", 3, "rad"), "torsion": ("TORSION", 4, "rad"),
    "coordination": ("COORDINATION", 2, "dimensionless"),
}
GROUP_CV_TYPES = {"com_distance", "coordination"}
_WALL_PARAMETERS = {"lower", "upper", "wall_kappa"}


def validate_metad_cvs(cvs, method=None):
    minimum, maximum = (2, 8) if method == "bias_exchange_metad" else (1, 4)
    if not isinstance(cvs, list) or not minimum <= len(cvs) <= maximum:
        raise ValidationError(f"此方法要求 {minimum}–{maximum} 个 CV。")
    if method in {"infrequent_metad", "bias_exchange_metad", "parallel_tempering_metad"} and any(
        isinstance(row, dict) and _WALL_PARAMETERS.intersection(row) for row in cvs
    ):
        raise ValidationError("此方法使用无额外墙势的 CV。")
    for i, row in enumerate(cvs, 1):
        try:
            _validate_cv_definition(row)
        except ValidationError as exc:
            raise ValidationError(f"CV {i}：{exc}") from exc


def _linear_terms(row):
    if set(row) & {"atoms", "groups", "r0_nm"}:
        raise ValidationError("线性组合通过 terms 定义各分量。")
    terms = row.get("terms")
    if not isinstance(terms, list) or not 2 <= len(terms) <= 8:
        raise ValidationError("线性组合需要 2–8 个非周期分量。")
    units = set()
    for term in terms:
        if not isinstance(term, dict) or set(term) - {"kind", "atoms", "groups", "r0_nm", "coefficient"}:
            raise ValidationError("线性组合分量需要基本 CV 与 coefficient。")
        kind = term.get("kind")
        if not isinstance(kind, str) or kind not in METAD_CV_TYPES or kind == "torsion":
            raise ValidationError("线性组合分量可使用距离、质心距离、键角或平滑配位数。")
        coefficient = finite_number(term.get("coefficient"), "线性组合系数")
        if coefficient == 0:
            raise ValidationError("线性组合系数须非零。")
        _validate_cv_definition({k: v for k, v in {**term, "sigma": 1.0}.items() if k != "coefficient"})
        units.add(METAD_CV_TYPES[kind][2])
    if len(units) != 1:
        raise ValidationError("线性组合分量应具有相同单位。")
    return terms, next(iter(units))


def _validate_cv_definition(row):
    if not isinstance(row, dict) or set(row) - {"kind", "atoms", "groups", "terms", "sigma", "r0_nm", *_WALL_PARAMETERS}:
        raise ValidationError("CV 包含无法识别的参数。")
    kind = row.get("kind")
    if kind == "linear":
        _, unit = _linear_terms(row)
    elif not isinstance(kind, str) or kind not in METAD_CV_TYPES or "terms" in row:
        raise ValidationError(f"CV 类型须为 {'、'.join(METAD_CV_TYPES)} 或 linear。")
    else:
        _, count, unit = METAD_CV_TYPES[kind]
        _validate_basic_cv(row, kind, count)
    sigma = finite_number(row.get("sigma"), f"sigma ({unit})", positive=True)
    limits = {bound: finite_number(row[bound], f"{bound} ({unit})") for bound in ("lower", "upper") if bound in row}
    strength = None
    if limits:
        if kind == "torsion":
            raise ValidationError("周期性扭转角需要专用边界定义，不能使用常规上下壁。")
        lower, upper = limits.get("lower"), limits.get("upper")
        if (kind != "linear" and any(value < 0 or (unit == "rad" and value > math.pi) for value in limits.values())) or (
            lower is not None and upper is not None and upper <= lower
        ):
            raise ValidationError("墙位置须匹配 CV 单位及定义域，且下壁小于上壁。")
        strength = finite_number(row.get("wall_kappa"), "wall_kappa", positive=True)
    elif "wall_kappa" in row:
        raise ValidationError("启用墙势力常数时必须指定下壁或上壁。")
    return sigma, limits, strength, unit


def _validate_basic_cv(row, kind, count):
    if kind in GROUP_CV_TYPES:
        selectors = row.get("groups")
        if not isinstance(selectors, list) or len(selectors) != 2 or "atoms" in row:
            raise ValidationError("质心距离和配位数需要两个分离的原子选择。")
    else:
        if "groups" in row:
            raise ValidationError("距离、键角和二面角请使用 atoms 选择。")
        selectors = [row.get("atoms")]
    for selector in selectors:
        if isinstance(selector, str) and selector.strip():
            continue
        if (not isinstance(selector, list) or not selector
                or any(type(value) is not int or value < 1 for value in selector)
                or len(selector) != len(set(selector))):
            raise ValidationError("原子选择须用 NDX 组名或不重复的正整数原子编号。")
        if kind not in GROUP_CV_TYPES and len(selector) != count:
            raise ValidationError(f"{kind} 需要 {count} 个原子。")
    if kind in GROUP_CV_TYPES:
        first, second = selectors
        if first == second or (isinstance(first, list) and isinstance(second, list) and set(first).intersection(second)):
            raise ValidationError("两个原子组不得共享原子。")
    if kind == "coordination":
        finite_number(row.get("r0_nm"), "配位数 R₀ (nm)", positive=True)
    elif "r0_nm" in row:
        raise ValidationError("只有配位数 CV 使用 R₀。")


def cv_definition_lines(row, label, groups, atom_count):
    lines = []
    kind = row["kind"]
    if kind == "linear":
        terms = row["terms"]
        labels = [f"{label}term{i}" for i in range(1, len(terms) + 1)]
        for term, name in zip(terms, labels):
            lines.extend(cv_definition_lines(term, name, groups, atom_count))
        coefficients = ",".join(str(float(term["coefficient"])) for term in terms)
        lines.append(f"{label}: COMBINE ARG={','.join(labels)} COEFFICIENTS={coefficients} "
                     f"POWERS={','.join('1' for _ in terms)} PERIODIC=NO")
        return lines
    action, count, _ = METAD_CV_TYPES[kind]
    if kind in GROUP_CV_TYPES:
        group_a, group_b = (resolve_atom_selection(group, groups, atom_count) for group in row["groups"])
        if set(group_a).intersection(group_b):
            raise ValidationError("两个原子组不得共享原子。")
        if kind == "coordination":
            lines.append(f"{label}: COORDINATION GROUPA={_atom_list(group_a)} GROUPB={_atom_list(group_b)} "
                         f"R_0={float(row['r0_nm'])} D_0=0 NN=6 MM=12")
        else:
            lines.extend(f"{label}{letter}: COM ATOMS={_atom_list(values)}"
                         for letter, values in (("a", group_a), ("b", group_b)))
            lines.append(f"{label}: DISTANCE ATOMS={label}a,{label}b")
    else:
        atoms = resolve_atom_selection(row["atoms"], groups, atom_count)
        if len(atoms) != count:
            raise ValidationError(f"{kind} 需要 {count} 个原子。")
        lines.append(f"{label}: {action} ATOMS={_atom_list(atoms)}")
    return lines


def build_metadynamics(cvs, groups, atom_count, params, *, well_tempered, acceleration=False):
    if not 1 <= len(cvs) <= 4:
        raise ValidationError("MetaD 支持 1–4 个 CV。")
    lines = ["UNITS LENGTH=nm ENERGY=kj/mol TIME=ps"]
    labels, widths, wall_biases, units = [], [], [], []
    for ordinal, row in enumerate(cvs, 1):
        label = f"cv{ordinal}"
        sigma, limits, strength, unit = _validate_cv_definition(row)
        lines.extend(cv_definition_lines(row, label, groups, atom_count))
        labels.append(label)
        units.append(unit)
        widths.append(sigma)
        for bound, value in limits.items():
            name = f"{label}_{bound}"
            lines.append(f"{name}: {bound.upper()}_WALLS ARG={label} AT={value} KAPPA={strength} EXP=2 EPS=1")
            wall_biases.append(f"{name}.bias")
    step_limit = params["steps"]
    if 2 * params["pace"] > step_limit:
        raise ValidationError("总步数至少应为 PACE 的两倍，以便沉积多个 Gaussian。")
    args = ",".join(labels)
    widths_string = ",".join(map(str, widths))
    meta = f"meta: METAD ARG={args} SIGMA={widths_string} HEIGHT={params['height_kj_mol']} PACE={params['pace']} FILE=HILLS"
    if well_tempered:
        meta += f" TEMP={params['temperature_K']} BIASFACTOR={params['bias_factor']}"
    if acceleration:
        meta += " ACCELERATION"
    lines.append(meta)
    written = [*labels, "meta.bias", *wall_biases]
    if acceleration:
        written.append("meta.acc")
        lines.append(f"PRINT ARG={','.join(written)} STRIDE=1 FILE=COLVAR FMT=%.16g")
    else:
        lines.append(f"PRINT ARG={','.join(written)} STRIDE={params['colvar_stride']} FILE=COLVAR")
    return "\n".join(lines) + "\n", units


def _plumed_table(path, min_rows=2, tracked=None):
    fields, count = None, 0
    minimum = final = None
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
                if tracked is not None:
                    if tracked not in fields:
                        raise ValidationError(f"{path.name} 缺少 {tracked} 序列。")
                    final = float(values[fields.index(tracked)])
                    minimum = final if minimum is None else min(minimum, final)
                count += 1
    if fields is None or count < min_rows:
        raise ValidationError(f"{path.name} 至少需要 {min_rows} 条经验证的 PLUMED 数据。")
    return (fields, count, minimum, final) if tracked is not None else (fields, count)


def _structure_atoms(path):
    if path.suffix.casefold() == ".pdb":
        atoms = parse_pdb_atoms(path)
        if any(atom.altloc for atom in atoms):
            raise ValidationError("请在结构中选定唯一构象，移除 PDB alternate location。")
    else:
        atoms, _ = identify_components(path)
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        if int(lines[1].strip()) != len(atoms) or len(lines) != len(atoms) + 3:
            raise ValidationError("GRO 需包含一帧完整坐标。")
    if not atoms or any(not all(math.isfinite(v) for v in (atom.x, atom.y, atom.z)) for atom in atoms):
        raise ValidationError("结构不能为空，坐标须为有限数。")
    return atoms


def _reference_records(atoms, weights):
    for index, occ, beta in weights:
        x, y, z = f"{atoms[index-1].x:8.3f}", f"{atoms[index-1].y:8.3f}", f"{atoms[index-1].z:8.3f}"
        if index > 99999 or any(len(value) != 8 for value in (x, y, z)):
            raise ValidationError("参考原子编号或坐标超出定宽 PDB 可表示范围。")
        yield f"ATOM  {index:5d}  C   UNK A   1    {x}{y}{z}{occ:6.2f}{beta:6.2f}\n"


def _target_reference(start, target, ndx, params, output):
    import numpy as np

    if not params["target_mapping_reviewed"]:
        raise ValidationError("请确认起始与目标结构的原子映射一一对应，选择的原子均已按周期边界拼合。")
    a, b = _structure_atoms(start), _structure_atoms(target)
    match_chain = start.suffix.casefold() == target.suffix.casefold() == ".pdb"
    def signature(atoms):
        return [(atom.name, atom.resname, atom.resid, atom.chain if match_chain else None) for atom in atoms]
    if signature(a) != signature(b):
        raise ValidationError("目标需与起始结构拥有一致的完整原子顺序、原子名和残基映射。")
    groups = read_index_atom_groups(ndx)
    align = resolve_atom_selection(params["align_group"], groups, len(a))
    measure = resolve_atom_selection(params["measure_group"], groups, len(a))
    for atoms in (a, b):
        fit = np.asarray([(atoms[i-1].x, atoms[i-1].y, atoms[i-1].z) for i in align])
        if len(fit) < 3 or np.linalg.matrix_rank(fit - fit.mean(axis=0), tol=1e-5) < 2:
            raise ValidationError("最优旋转对齐需要至少三个非共线原子。")
    align, measure = set(align), set(measure)
    weights = [(index, float(index in align), float(index in measure)) for index in sorted(align | measure)]
    output.write_text("".join(_reference_records(b, weights)) + "END\n", encoding="ascii")


def _plumed_kernel(inputs, version):
    capability = re.search(r"(?mi)^\s*plumed\s+support\s*:\s*(\S+)", version)
    if capability and capability[1].lower() in {"disabled", "no"}:
        raise DependencyError("当前 GROMACS 构建禁用了 PLUMED。请选择已启用 PLUMED 的 GROMACS。")
    kernel = inputs.get("plumed_kernel") or os.environ.get("PLUMED_KERNEL", "")
    if not kernel and not capability:
        raise DependencyError("旧版 GROMACS 需要显式配置 PLUMED 内核。请指定 libplumedKernel.so 或对应动态库。")
    return {"PLUMED_KERNEL": str(kernel)} if kernel else None


def _check_thermostat(base, temperature):
    try:
        thermostat_targets = [float(value) for value in base["ref-t"].split()]
    except (KeyError, ValueError) as exc:
        raise ValidationError("WT-MetaD 需要明确的恒温 ref-t。") from exc
    mode = base["integrator"].casefold()
    if ((mode != "sd" and base.get("tcoupl", "").casefold() not in {"v-rescale", "nose-hoover"})
            or set(base.get("annealing", "no").casefold().split()) != {"no"}
            or not thermostat_targets or any(not math.isclose(value, temperature, abs_tol=0.01, rel_tol=0)
                                             for value in thermostat_targets)):
        raise ValidationError("WT-MetaD 温度必须与基础模拟的恒温系综一致。")


def run_plumed(method, inputs, params, folder, gmx, command):
    probe = command([gmx, "--version"], timeout=30, echo_output=False)
    version = probe.stdout + "\n" + probe.stderr
    environment = _plumed_kernel(inputs, version)
    native_inputs = [Path(environment["PLUMED_KERNEL"])] if environment else []
    tmpi = re.search(r"(?mi)^\s*MPI\s+library:\s*thread_mpi\b", version) is not None
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    if max(params["stride"], params["colvar_stride"]) > params["steps"]:
        raise ValidationError("输出间隔不能超过采样步数。")
    colvar = folder / "COLVAR"
    plumed = folder / "plumed.dat"
    outputs = {"colvar": colvar}
    metadata = {"time_semantics": "biased_or_driven", "time_step_ps": dt}
    if method == "adaptive_path_metad":
        from .research_adaptive_path import build_adaptive_path

        _check_thermostat(base, params["temperature_K"])
        text, path_reference, adapted, details = build_adaptive_path(inputs, params, folder)
        outputs.update({"hills": folder / "HILLS", "adapted_path": adapted})
        native_inputs.append(path_reference)
        metadata.update(details, topology_sha256=hash_file_sha256(inputs["topology"]),
                        time_semantics="time_dependent_geometric_path_and_bias",
                        cv_units=["dimensionless", "nm"] if params["bias_path_deviation"] else ["dimensionless"])
    elif method == "path_metad":
        from .research_path_metad import build_path_metadynamics

        _check_thermostat(base, params["temperature_K"])
        text, path_reference, details = build_path_metadynamics(inputs, params, folder)
        outputs["hills"] = folder / "HILLS"
        native_inputs.append(path_reference)
        metadata.update(details)
    elif method == "funnel_metad":
        from .research_funnel import build_funnel

        _check_thermostat(base, params["temperature_K"])
        text, reference, details = build_funnel(inputs, params, folder)
        outputs["hills"] = folder / "HILLS"
        native_inputs.append(reference)
        metadata.update(details)
    elif method == "tmd":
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
        if params["target_mode"] != "disabled":
            from .research_target_state import tmd_target_deck

            text += tmd_target_deck(params, read_index_atom_groups(inputs["index"]),
                                    len(_structure_atoms(inputs["structure"])))
            outputs["target_trace"] = folder / "TARGET_TRACE"
        native_inputs.append(target)
        metadata.update({"interpretation": "Driven RMSD path. Target accessibility is not established.",
                         "target_rmsd_nm": stop, "topology_sha256": hash_file_sha256(inputs["topology"])})
    else:
        group_map = read_index_atom_groups(inputs["index"])
        atom_count = len(_structure_atoms(inputs["structure"]))
        wt = method == "wt_metad"
        if wt:
            _check_thermostat(base, params["temperature_K"])
        text, units = build_metadynamics(params["cvs"], group_map, atom_count, params, well_tempered=wt)
        outputs["hills"] = folder / "HILLS"
        metadata.update({"cv_units": units, "well_tempered": wt,
                         "walls_applied": any("wall_kappa" in row for row in params["cvs"])})
    plumed.write_text(text, encoding="ascii")
    settings = {**base, "nsteps": params["steps"], "init-step": 0, "tinit": 0,
                "nstxout-compressed": params["stride"], "compressed-x-grps": ""}
    files = run_native_stage(folder, method, gmx, command, params, settings=settings, gro=inputs["structure"],
                             top=inputs["topology"], ndx=inputs["index"], plumed=plumed, extra_files=outputs,
                             resume=False, tmpi=tmpi, plumed_inputs=native_inputs, engine_env=environment,
                             require_final_structure=method != "tmd" or params["target_mode"] != "first")
    files["plumed_input"] = plumed
    native_log = folder / "PLUMED.OUT"
    if native_log.is_file():
        files["plumed_log"] = native_log
    if method == "tmd":
        min_rows = 1 if params["target_mode"] == "first" else 2
        _, count, minimum, final = _plumed_table(files["colvar"], min_rows=min_rows, tracked="r")
        if params["target_mode"] != "disabled":
            from .research_target_state import audit_tmd_target

            metadata.update(audit_tmd_target(files, params, dt, command, gmx))
        metadata.update({"colvar_rows": count, "minimum_rmsd_nm": minimum, "final_rmsd_nm": final,
                         "within_target_tolerance": minimum <= stop + params["target_tolerance_nm"]})
        files["target_reference"] = target
    else:
        metadata["colvar_rows"] = _plumed_table(files["colvar"])[1]
        metadata["deposited_hills"] = _plumed_table(files["hills"])[1]
        if method in {"path_metad", "adaptive_path_metad"}:
            files["path_reference"] = path_reference
        if method == "adaptive_path_metad":
            from .research_adaptive_path import audit_adaptive_path

            metadata.update(audit_adaptive_path(path_reference, adapted, metadata["atom_count"], params["steps"], dt))
        if method == "funnel_metad":
            files["funnel_reference"] = reference
    return files, metadata




def reconstruct_fes(method, inputs, params, folder, _gmx, command):
    from shutil import copyfile

    from .research_methods import DataType
    from .research_tasks import read_bundle

    exchanging = method == "exchange_metad_fes"
    payload, files = read_bundle(inputs["sampling"], DataType.METAD_EXCHANGE_RUN if exchanging else DataType.BIASED)
    source = payload["metadata"]
    family = source.get("method")
    supported = {"bias_exchange_metad", "parallel_tempering_metad"} if exchanging else {"metad", "wt_metad", "path_metad", "mw_metad"}
    if family not in supported:
        raise ValidationError("FES 需要来自标准或良调 MetaD 的 HILLS。")
    if source.get("walls_applied") is not False:
        raise ValidationError("该重构不处理额外墙势。")
    details = {}
    if exchanging:
        slot = params["slot"]
        units_by_slot, temps = source.get("cv_units_by_slot"), source.get("temperatures_K")
        if not isinstance(units_by_slot, list) or not isinstance(temps, list) or len(units_by_slot) != len(temps) or slot >= len(temps):
            raise ValidationError("交换结果缺少选定槽位的 CV 与温度。")
        units = units_by_slot[slot]
        details = {"source_slot": slot, "source_temperature_K": finite_number(temps[slot], "槽温度", positive=True)}
        roles = [f"replica-{slot:03d}/hills"]
    else:
        units = source.get("cv_units")
        roles = source.get("hills_roles") if family == "mw_metad" else ["hills"]
    if not isinstance(units, list) or len(units) not in (1, 2) or not all(unit in ("nm", "rad", "dimensionless", "nm²") for unit in units):
        raise ValidationError("当前 HILLS 重构需要带单位的 1–2 个 CV。")
    plumed = inputs["plumed"]
    if (not isinstance(roles, list) or not 1 <= len(roles) <= 8
            or not all(isinstance(role, str) and role in files for role in roles)
            or len(roles) != len(set(roles)) or len(roles) != len({files[role] for role in roles})
            or (family == "mw_metad" and len(roles) < 2)):
        raise ValidationError("HILLS 文件或多行者清单不完整。")
    hills = []
    for i, role in enumerate(roles):
        staged = folder / ("HILLS" if len(roles) == 1 else f"HILLS.{i}")
        copyfile(files[role], staged)
        header, _ = _plumed_table(staged)
        if not {"time", "height", "biasf"}.issubset(header):
            raise ValidationError("HILLS 缺少时间、Gaussian 高度或偏置因子字段。")
        hills.append(staged)
    output = folder / "fes.dat"
    command([str(plumed), "sum_hills", "--hills", ",".join(file.name for file in hills), "--outfile", output.name,
             "--bin", ",".join([str(params["bins"])] * len(units)), "--mintozero"],
            cwd=folder, required_inputs=[plumed, *hills], expected_outputs=[output])
    fields, rows = _plumed_table(output)
    if len(fields) < len(units) + 1 or "file.free" not in fields:
        raise ValidationError("未获得 PLUMED 的相对 FES 网格。")
    return {"fes": output, **{file.name: file for file in hills}}, {
        "estimator": "plumed_sum_hills", "quantity": "relative_fes",
        "source_method": family, "hills_files": len(hills), "cv_units": units, "energy_unit": "kJ/mol", "grid_rows": rows,
        **details,
        "interpretation": "The reconstructed surface requires an independent convergence assessment.",
    }
