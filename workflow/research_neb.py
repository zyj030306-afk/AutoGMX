"""Fixed-endpoint NEB and zero-temperature strings driven by GROMACS rerun forces."""

import csv
import math
import re

import numpy as np

from .errors import ValidationError
from .research_plumed import _structure_atoms, resolve_atom_selection
from .research_pulling import numeric_xvg, validate_dynamics_mdp, write_mdp
from .system_builder import read_index_atom_groups


def band_forces(images, energies, forces, spring, *, climb=False):
    """Henkelman–Jónsson energy-weighted tangent with optional climbing image."""
    count = len(images)
    positions = images.reshape(count, -1)
    true_forces = forces.reshape(count, -1)
    result = np.zeros_like(true_forces)
    climb_image = int(np.argmax(energies[1:-1])) + 1 if climb else None
    for i in range(1, count - 1):
        back, forward = positions[i] - positions[i-1], positions[i+1] - positions[i]
        left, current, right = energies[i-1:i+2]
        back_len, forward_len = np.linalg.norm(back), np.linalg.norm(forward)
        if min(back_len, forward_len) <= 1e-9:
            raise ValidationError("NEB 出现重合的相邻图像。")
        if right > current > left:
            tangent = forward
        elif right < current < left:
            tangent = back
        else:
            small, large = sorted((abs(right - current), abs(left - current)))
            if right == left:
                tangent = forward / forward_len + back / back_len
            elif right > left:
                tangent = forward * large + back * small
            else:
                tangent = forward * small + back * large
        magnitude = np.linalg.norm(tangent)
        if not math.isfinite(magnitude) or magnitude <= 1e-12:
            raise ValidationError("NEB 切线退化，请调整初始路径中间构象。")
        tangent /= magnitude
        parallel = np.dot(true_forces[i], tangent) * tangent
        if i == climb_image:
            result[i] = true_forces[i] - 2 * parallel
        else:
            result[i] = true_forces[i] - parallel + spring * (forward_len - back_len) * tangent
    return result.reshape(images.shape), climb_image


def _gro_image(path):
    atoms = _structure_atoms(path)
    try:
        box = tuple(float(value) for value in path.read_text(encoding="utf-8-sig").splitlines()[-1].split())
    except ValueError as exc:
        raise ValidationError("NEB 结构包含无效的 GRO 盒向量。") from exc
    if len(box) != 3 or not all(math.isfinite(value) and value > 0 for value in box):
        raise ValidationError("NEB 当前使用相同的正交周期盒。")
    ids = [(atom.resid, atom.resname, atom.name) for atom in atoms]
    coordinates = np.asarray([(atom.x, atom.y, atom.z) for atom in atoms]) / 10
    return ids, coordinates, box


def _initial_band(anchors, selected, count):
    lengths = np.linalg.norm(np.diff(anchors[:, selected], axis=0).reshape(len(anchors)-1, -1), axis=1)
    if np.any(lengths <= 1e-9):
        raise ValidationError("NEB 的端点和中间构象须在移动组上互不重合。")
    distances = np.r_[0, lengths.cumsum()]
    samples = np.linspace(0, distances[-1], count)
    flat = anchors.reshape(len(anchors), -1)
    band = np.column_stack([np.interp(samples, distances, series) for series in flat.T])
    return band.reshape(count, *anchors.shape[1:])


def _write_g96(path, images, box):
    with path.open("w", encoding="ascii") as stream:
        stream.write("TITLE\nPotential-energy path images, time column denotes image index\nEND\n")
        for i, image in enumerate(images):
            stream.write(f"TIMESTEP\n{i:15d}{float(i):15.9f}\nEND\nPOSITIONRED\n")
            for xyz in image:
                line = [f"{value:15.9f}" for value in xyz]
                if not all(len(field) == 15 for field in line):
                    raise ValidationError("NEB 坐标超出 G96 的定宽表示范围。")
                stream.write("".join(line) + "\n")
            stream.write("END\nBOX\n" + "".join(f"{value:15.9f}" for value in box) + "\nEND\n")


def run_potential_path(method, inputs, params, folder, gmx, command):
    string = method == "potential_string"
    label = "String" if string else "NEB"
    climb_after = params.get("climb_after", 0)
    if not params["geometry_reviewed"]:
        raise ValidationError("请确认端点及中间构象使用同一原子顺序、固定盒和连续的周期像。")
    if climb_after > params["iterations"]:
        raise ValidationError("攀爬图像启动迭代数不得超过总优化迭代。")
    a_ids, first, box = _gro_image(inputs["structure"])
    groups = read_index_atom_groups(inputs["index"])
    selected = np.asarray(resolve_atom_selection(params["moving_group"], groups, len(a_ids))) - 1
    fixed = np.ones(len(a_ids), dtype=bool)
    fixed[selected] = False
    anchors = [first]
    for key in ("waypoint", "target"):
        if key not in inputs:
            continue
        ids, coords, other_box = _gro_image(inputs[key])
        if ids != a_ids or other_box != box or not np.array_equal(coords[fixed], first[fixed]):
            raise ValidationError("各构象必须具有相同原子顺序、盒长和固定原子坐标。")
        if np.any(np.abs(coords[selected] - anchors[-1][selected]) >= np.array(box) / 2):
            raise ValidationError("构象间位移跨过半个盒长。请先将端点置于连续的周期像。")
        anchors.append(coords)

    base, _ = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    incompatible = (r"(?mi)^\s*\[\s*(?:constraints|settles|virtual_sites\w*|"
                    r"(?:position|distance|orientation|angle|dihedral)_restraints\w*)\s*\]")
    if (base.get("pbc", "xyz").casefold() != "xyz" or base.get("constraints", "none").casefold() != "none"
            or base.get("freezegrps", "").strip() or base.get("acc-grps", "").strip()
            or any(value.strip() and key.startswith("electric-field-") for key, value in base.items())
            or re.search(incompatible, inputs["topology"].read_text(encoding="utf-8-sig"))):
        raise ValidationError("当前 NEB 需要固定 XYZ 周期盒与无约束、虚拟点、外力或位置限制的拓扑和 MDP。")

    count = params["images"]
    settings = {**base, "integrator": "md", "nsteps": count, "init-step": 0, "tinit": 0, "pbc": "xyz",
                "gen-vel": "no", "continuation": "no", "tcoupl": "no", "pcoupl": "no", "comm-mode": "none",
                "nstfout": 1, "nstxout": 0, "nstvout": 0, "nstxout-compressed": 0, "nstcalcenergy": 1,
                "nstenergy": 1}
    mdp, processed, tpr = (folder / name for name in ("path.mdp", "processed.mdp", "path.tpr"))
    write_mdp(mdp, settings)
    command([gmx, "grompp", "-f", str(mdp), "-po", str(processed), "-c", str(inputs["structure"]),
             "-p", str(inputs["topology"]), "-n", str(inputs["index"]), "-o", str(tpr)],
            required_inputs=[mdp, inputs["structure"], inputs["topology"], inputs["index"]],
            expected_outputs=[tpr, processed])
    binary = command([gmx, "--version"], echo_output=False, timeout=30)
    thread_mpi = re.search(r"(?mi)^\s*MPI\s+library:\s*thread_mpi\b", binary.stdout + "\n" + binary.stderr)
    files = {"trajectory": folder / "images.g96", "tpr": tpr, "mdp": mdp, "effective_mdp": processed,
             "iterations": folder / "iterations.csv", "profile": folder / "potential-profile.csv",
             "native_energy": folder / "potential.xvg", "native_forces": folder / "forces.xvg"}
    force_group = folder / "force-atoms.ndx"
    force_group.write_text("[ Path_Forces ]\n" + " ".join(str(i+1) for i in selected) + "\n", encoding="ascii")
    files["force_group"] = force_group
    step_ids = np.arange(count)
    images = _initial_band(np.asarray(anchors), selected, count)
    log, edr, trr = (folder / f"forces.{ext}" for ext in ("log", "edr", "trr"))
    runtime_env = {"GMX_MAXBACKUP": "-1"}
    rerun = [gmx, "mdrun", "-s", str(tpr), "-rerun", str(files["trajectory"]), "-deffnm", "forces",
             "-ntomp", str(params["threads"]), "-nb", "cpu", "-pme", "cpu", "-bonded", "cpu"]
    if thread_mpi:
        rerun += ["-ntmpi", "1"]

    with files["iterations"].open("w", newline="", encoding="utf-8") as stream:
        trace = csv.writer(stream)
        trace.writerow(["iteration", "max_atomic_residual_kj_mol_nm", "max_potential_kj_mol", "climbing_image"])
        for iteration in range(params["iterations"] + 1):
            command.runner.raise_if_cancelled()
            _write_g96(files["trajectory"], images, box)
            command(rerun, env=runtime_env, required_inputs=[tpr, files["trajectory"]], expected_outputs=[log, edr, trr],
                    echo_output=False)
            if "invalid force" in log.read_text(encoding="utf-8", errors="replace").casefold():
                raise ValidationError("GROMACS 在路径图像上报告了无效力。")
            command([gmx, "energy", "-f", str(edr), "-o", str(files["native_energy"]), "-xvg", "none", "-dp"],
                    stdin="Potential\n0\n", env=runtime_env, required_inputs=[edr],
                    expected_outputs=[files["native_energy"]], echo_output=False)
            command([gmx, "traj", "-s", str(tpr), "-f", str(trr), "-n", str(force_group), "-of", str(files["native_forces"]),
                     "-xvg", "none", "-nocom", "-nopbc"], stdin="0\n", env=runtime_env, required_inputs=[tpr, trr, force_group],
                    expected_outputs=[files["native_forces"]], echo_output=False)
            energies = np.asarray(numeric_xvg(files["native_energy"], columns=2))
            force_rows = np.asarray(numeric_xvg(files["native_forces"], columns=1 + 3 * len(selected)))
            if not (np.array_equal(energies[:, 0], step_ids) and np.array_equal(force_rows[:, 0], step_ids)):
                raise ValidationError("GROMACS 未按图像编号返回一一对应的势能和力。")
            active = images[:, selected]
            potential = energies[:, 1]
            climbing = climb_after > 0 and iteration >= climb_after
            true_forces = force_rows[:, 1:].reshape(active.shape)
            residual_forces, climb_image = band_forces(active, potential, true_forces,
                                                       params.get("spring_kj_mol_nm2", 0), climb=climbing)
            max_by_image = np.linalg.norm(residual_forces, axis=2).max(axis=1)
            residual = float(max_by_image.max())
            trace.writerow([iteration, residual, float(potential.max()), climb_image])
            command.emit(f"{label} 迭代 {iteration} · 最大原子残力 {residual:.5g} kJ/mol/nm")
            converged = residual <= params["force_tolerance"] and (climbing or not climb_after)
            if converged or iteration == params["iterations"]:
                break
            displacement_forces = true_forces if string else residual_forces
            step_limit = np.linalg.norm(displacement_forces[1:-1], axis=2).max(axis=1)
            scale = np.minimum(params["step_scale"], params["max_displacement_nm"] / np.maximum(step_limit, 1e-30))
            images[1:-1, selected] += displacement_forces[1:-1] * scale[:, None, None]
            if string:
                images = _initial_band(images, selected, count)
            if not np.isfinite(images).all() or np.any(np.abs(np.diff(images[:, selected], axis=0)) >= np.array(box) / 2):
                raise ValidationError("路径优化产生非有限坐标或相邻图像跨越半个盒长。请减小松弛步长并检查初始路径。")

    path_lengths = np.r_[0, np.linalg.norm(np.diff(images[:, selected], axis=0).reshape(count-1, -1), axis=1).cumsum()]
    with files["profile"].open("w", newline="", encoding="utf-8") as stream:
        table = csv.writer(stream)
        table.writerow(["image", "path_length_nm", "potential_kj_mol", "relative_to_start_kj_mol", "max_atomic_residual_kj_mol_nm"])
        table.writerows((i, path_lengths[i], potential[i], potential[i] - potential[0], max_by_image[i]) for i in range(count))
    files.update(native_log=log, energy=edr, force_trajectory=trr)
    return files, {"images": count, "moving_atoms": len(selected), "iterations_completed": iteration,
                   "convergence": "force_tolerance_met" if converged else "iteration_limit_reached",
                   "max_atomic_residual_kj_mol_nm": residual, "climbing_image": climb_image,
                   "optimizer": "zero_temperature_string" if string else "nudged_elastic_band",
                   "potential_barrier_from_start_kj_mol": float(potential.max() - potential[0]),
                   "interpretation": "Fixed-cell potential-energy path with fixed endpoints, no physical trajectory time."}
