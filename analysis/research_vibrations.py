"""Native isolated-molecule normal modes and trajectory quasi-harmonic modes."""

import csv
import math
import re

import numpy as np
from scipy.constants import Boltzmann, R, atomic_mass, c, hbar

from workflow.errors import DependencyError, ValidationError
from workflow.research_hybrid_topology import _one_block, _read_blocks
from workflow.research_plumed import _structure_atoms
from workflow.research_pulling import numeric_xvg, write_mdp

from .research_transport import analysis_arguments, analysis_index


def _mode_values(path, count):
    rows = numeric_xvg(path, columns=2)
    if [index for index, _ in rows] != list(range(1, count+1)):
        raise ValidationError(f"{path.name} 的原生模式编号与所选原子数不符。")
    return np.asarray([value for _, value in rows])


def run_nma(_method, inputs, params, folder, gmx, command):
    if not params["structure_reviewed"]:
        raise ValidationError("请先核对完整、未跨周期边界的单分子构象与拓扑原子顺序。")
    source, topology = inputs["structure"], inputs["topology"]
    if source.suffix.casefold() == ".pdb" and len(re.findall(r"(?m)^MODEL\s+", source.read_text(encoding="utf-8"))) > 1:
        raise ValidationError("NMA 需要单帧结构。")
    atoms = _structure_atoms(source)
    xyz = np.asarray([(atom.x, atom.y, atom.z) for atom in atoms]) / 10
    count = len(atoms)
    if not 3 <= count <= 1000 or np.linalg.matrix_rank(xyz-xyz.mean(axis=0), tol=1e-5) < 2:
        raise ValidationError("NMA 支持 3–1000 个原子的非线性单分子。")
    if params["mode"] > 3*count-6:
        raise ValidationError("动画的内部模式编号超过 3N−6。")
    blocks = _read_blocks(topology)
    molecules = _one_block(blocks, "molecules")
    if (len(molecules) != 1 or len(molecules[0]) != 2 or molecules[0][1] != "1"
            or any(re.search(r"^(?:constraints|settles|virtual_sites|intermolecular_interactions)|restraints", name)
                   for name, _ in blocks)):
        raise ValidationError("NMA 需要单分子、无约束、虚拟点和外加限制的展开 TOP。")
    version = command([gmx, "--version"], echo_output=False, timeout=30)
    info = version.stdout + "\n" + version.stderr
    if not re.search(r"(?mi)^\s*Precision:\s*double\b", info):
        raise DependencyError("NMA 需要双精度 GROMACS，例如 WSL 中的 gmx_mpi_d。")
    rank_flags = ["-ntmpi", 1] if re.search(r"(?mi)^\s*MPI library:\s*thread_mpi\b", info) else []
    runtime = ["-ntomp", params["threads"], "-nb", "cpu", *rank_flags]

    # Use a cubic box with the entire molecule well inside both cutoffs and far
    # from every periodic image. Disable cutoff shifts for direct vacuum forces.
    cutoff = float(np.linalg.norm(np.ptp(xyz, axis=0))) + .5
    box = 4*cutoff
    initial = folder / "boxed.g96"
    command([gmx, "editconf", "-f", source, "-o", initial, "-c", "-box", box, box, box])
    settings = {"constraints": "none", "cutoff-scheme": "Verlet", "pbc": "xyz", "nstlist": 1,
                "coulombtype": "Cut-off", "coulomb-modifier": "None", "rcoulomb": cutoff,
                "vdwtype": "Cut-off", "vdw-modifier": "None", "rvdw": cutoff, "rlist": cutoff,
                "emtol": params["force_tolerance"], "emstep": .001, "nstxout": 0}
    min_mdp, min_tpr = folder / "min.mdp", folder / "min.tpr"
    min_g96, min_trr, min_log = (folder / f"min.{suffix}" for suffix in ("g96", "trr", "log"))
    write_mdp(min_mdp, {**settings, "integrator": "cg", "nsteps": params["min_steps"]})
    command([gmx, "grompp", "-f", min_mdp, "-c", initial, "-p", topology, "-o", min_tpr,
             "-po", folder / "min-effective.mdp"])
    command([gmx, "mdrun", "-s", min_tpr, "-deffnm", "min", "-c", min_g96, *runtime], expected_outputs=[min_trr, min_g96])
    force = re.search(r"(?mi)^Maximum force\s*=\s*([0-9.eE+-]+)", min_log.read_text(encoding="utf-8"))
    if force is None or not 0 <= float(force[1]) <= params["force_tolerance"]:
        raise ValidationError("能量最小化未达到指定最大力，停止计算 Hessian。")
    coords = re.search(r"(?ms)^POSITION\s*\n(.*?)^END\b", min_g96.read_text(encoding="utf-8"))
    minimized = np.asarray([row.split()[-3:] for row in coords[1].splitlines()], dtype=float) if coords else np.empty((0, 3))
    if (minimized.shape != (count, 3) or not np.isfinite(minimized).all()
            or np.linalg.norm(np.ptp(minimized, axis=0)) >= cutoff - .05
            or np.linalg.matrix_rank(minimized-minimized.mean(axis=0), tol=1e-5) < 2):
        raise ValidationError("最小化结构不满足非线性全原子与全对截断范围检查。")

    mdp, tpr, hessian = (folder / name for name in ("nm.mdp", "nm.tpr", "hessian.mtx"))
    write_mdp(mdp, {**settings, "integrator": "nm"})
    command([gmx, "grompp", "-f", mdp, "-c", min_g96, "-t", min_trr, "-p", topology, "-o", tpr,
             "-po", folder / "nm-effective.mdp"])
    command([gmx, "mdrun", "-s", tpr, "-deffnm", "nm", "-mtx", hessian, *runtime], expected_outputs=[hessian])
    freq, eig, vectors = (folder / name for name in ("wavenumbers.xvg", "eigenvalues.xvg", "eigenvectors.trr"))
    command([gmx, "nmeig", "-s", tpr, "-f", hessian, "-first", 1, "-last", -1, "-m",
             "-of", freq, "-ol", eig, "-v", vectors, "-T", params["temperature_K"]])
    eigenvalues = _mode_values(eig, 3*count)
    wavenumbers = _mode_values(freq, 3*count)
    rigid = float(np.max(np.abs(eigenvalues[:6])))
    if rigid > max(.001, eigenvalues[-1]*1e-8) or eigenvalues[6] <= 2*rigid or min(wavenumbers[6:]) <= 0:
        raise ValidationError("Hessian 未分离六个刚体零模与正内部振动模。请检查构象、收敛和柔性自由度。")
    animation, table = folder / "normal-mode.pdb", folder / "vibrational-modes.csv"
    command([gmx, "nmtraj", "-s", tpr, "-v", vectors, "-eignr", params["mode"]+6,
             "-nframes", params["animation_frames"], "-temp", params["temperature_K"], "-o", animation],
            expected_outputs=[animation])
    with table.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(["internal_mode", "gromacs_mode", "eigenvalue_ps_inverse_squared", "wavenumber_cm_inverse"])
        writer.writerows((i-5, i+1, eigenvalues[i], wavenumbers[i]) for i in range(6, 3*count))
    return {"modes": table, "hessian": hessian, "eigenvalues": eig, "eigenvectors": vectors, "wavenumbers": freq,
            "animation": animation, "minimized_structure": min_g96, "minimization_full_precision": min_trr,
            "minimization_log": min_log, "hessian_log": folder / "nm.log", "minimization_mdp": folder / "min-effective.mdp",
            "hessian_mdp": folder / "nm-effective.mdp", "tpr": tpr}, {
        "quantity": "isolated_molecule_mass_weighted_hessian", "atoms": count, "internal_modes": 3*count-6,
        "maximum_force_kj_mol_nm": float(force[1]), "max_rigid_eigenvalue_abs_ps2_inverse": rigid,
        "animation_internal_mode": params["mode"], "animation_time_semantics": "synthetic_oscillation",
    }


def quasi_harmonic_spectrum(values, temperature):
    variance_si = np.asarray(values) * atomic_mass * 1e-18
    angular_frequency = np.sqrt(Boltzmann * temperature / variance_si)
    argument = hbar * angular_frequency / (Boltzmann * temperature)
    partition = -np.expm1(-argument)
    entropy = R * (argument*np.exp(-argument) / partition - np.log(partition))
    return angular_frequency / (2*np.pi*c*100), entropy


def run_qha(_method, inputs, params, folder, gmx, command):
    if not params["ensemble_reviewed"]:
        raise ValidationError("请先核对平衡无偏轨迹与 TPR 对应、拟合原子非共线，并在输入前拼合周期边界。")
    args = analysis_arguments(inputs, params)
    index = folder / "analysis.ndx"
    count = analysis_index(inputs["index"], index, {"QhaAtoms": params["atom_group"]})["QhaAtoms"]
    if not 3 <= count <= 1000:
        raise ValidationError("QHA 需要 3–1000 个用于拟合及协方差计算的原子。")
    eig, vectors, average, log = (folder / name for name in ("eigenvalues.xvg", "eigenvectors.trr", "average.pdb", "covar.log"))
    result = command([gmx, "covar", *args, "-n", index, "-fit", "-noref", "-mwa", "-nopbc", "-o", eig,
                      "-v", vectors, "-av", average, "-l", log], stdin="0\n0\n")
    frames = re.search(r"(?m)^Read (\d+) frames from ", log.read_text(encoding="utf-8"))
    if not frames or int(frames[1]) < 4 or re.search(
        r"number of atoms in structure file .*trajectory .*do not\s+match", result.stderr, re.I,
    ):
        raise ValidationError("QHA 需要与 TPR 全原子映射相同的至少四帧有效构象。")
    if not re.search(r'(?m)^@\s*yaxis\s+label\s+"\(u nm', eig.read_text(encoding="utf-8")):
        raise ValidationError("原生协方差谱缺少质量加权单位 u·nm²。")
    values = _mode_values(eig, 3*count)
    # Native mixed-precision fitting and covariance can leave small residuals
    # in the rigid-mode subspace. Apply a relative floor to the spectrum.
    threshold = max(1e-10, values[0]*1e-6)
    rank = int(np.count_nonzero(values > threshold))
    if not rank or values[-1] < -threshold or any(np.diff(values) > threshold) or rank > 3*count-6:
        raise ValidationError("协方差谱不符合质量加权、去除六个刚体自由度后的非负谱。")
    temperature = params["temperature_K"]
    waves, entropy = quasi_harmonic_spectrum(values[:rank], temperature)
    if not np.isfinite(waves).all() or not np.isfinite(entropy).all():
        raise ValidationError("准谐频率或熵超出可表示范围。")
    table = folder / "quasi-harmonic-modes.csv"
    with table.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(["mode", "variance_u_nm2", "wavenumber_cm_inverse", "entropy_j_mol_k"])
        writer.writerows(zip(range(1, rank+1), values[:rank], waves, entropy))
    return {"modes": table, "eigenvalues": eig, "eigenvectors": vectors, "average": average, "covariance_log": log,
            "index": index}, {
        "quantity": "quasi_harmonic_selected_coordinate_entropy", "temperature_K": temperature, "atoms": count,
        "frames": int(frames[1]),
        "retained_modes": rank, "maximum_internal_modes": 3*count-6, "variance_threshold_u_nm2": float(threshold),
        "retained_mode_entropy_j_mol_k": math.fsum(entropy), "full_internal_rank": rank == 3*count-6,
    }
