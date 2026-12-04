"""PLUMED adaptive geometric RMSD paths and fixed reference export."""

import math
import re
from shutil import copyfile

import numpy as np

from .errors import ValidationError
from .research_methods import DataType
from .research_path_metad import read_path_frames, stage_path_reference
from .research_tasks import read_bundle


def build_adaptive_path(inputs, params, folder):
    reference, milestones, atoms = stage_path_reference(inputs, params, folder, minimum_frames=3)
    update, steps = params["path_update_steps"], params["steps"]
    if steps % update or steps < 2 * max(update, params["pace"]):
        raise ValidationError("总步数须为路径更新间隔的整数倍，并至少覆盖两次路径更新与 Gaussian 沉积。")
    output = folder / "adapted-path.pdb"
    args, widths = "path.s", str(params["sigma_s"])
    if params["bias_path_deviation"]:
        args += ",path.z"
        widths += f",{params['sigma_z_nm']}"
    lines = [
        "UNITS LENGTH=nm ENERGY=kj/mol TIME=ps",
        f"path: ADAPTIVE_PATH TYPE=OPTIMAL REFERENCE={reference.name} FIXED=1,{milestones} "
        f"UPDATE={update} HALFLIFE={params['halflife_steps'] or -1} TOLERANCE={params['reparameterize_tolerance']} "
        f"WFILE={output.name} WSTRIDE={steps}",
        f"meta: METAD ARG={args} SIGMA={widths} HEIGHT={params['height_kj_mol']} PACE={params['pace']} "
        f"TEMP={params['temperature_K']} BIASFACTOR={params['bias_factor']} FILE=HILLS",
        f"PRINT ARG=path.s,path.z,meta.bias STRIDE={params['colvar_stride']} FILE=COLVAR",
    ]
    return "\n".join(lines) + "\n", reference, output, {"path_milestones": milestones, "atom_count": atoms}


def audit_adaptive_path(reference, output, atoms, steps, dt):
    with output.open(encoding="utf-8") as handle:
        header = handle.readline().strip()
    match = re.fullmatch(r"# PATH AT STEP (\d+) TIME (\S+)", header)
    if not match or int(match[1]) != steps or not math.isclose(float(match[2]), steps * dt, rel_tol=0, abs_tol=1e-6):
        raise ValidationError("PLUMED 未写出预期末步的自适应路径。")
    initial, weights = read_path_frames(reference, atoms, minimum_frames=3)
    final, final_weights = read_path_frames(output, atoms, minimum_frames=3)
    if weights != final_weights or len(initial) != len(final):
        raise ValidationError("自适应路径改变了里程碑数量或原子映射权重。")
    # PLUMED writes each configuration in its RMSD fitting frame. Undo rigid
    # translation and rotation before measuring node displacement.
    fit_weights = np.asarray([weight for _, weight, _ in weights])
    shifts = []
    for start, end in zip(initial, final, strict=True):
        a, b = (np.asarray([row[3] for row in frame]) for frame in (start, end))
        a -= np.average(a, axis=0, weights=fit_weights)
        b -= np.average(b, axis=0, weights=fit_weights)
        left, _, right = np.linalg.svd((b * fit_weights[:, None]).T @ a)
        left[:, -1] *= np.sign(np.linalg.det(left @ right))
        shifts.append(float(np.linalg.norm(b @ (left @ right) - a, axis=1).max() / 10))
    # The native PDB rounds coordinates to 0.001 Å.
    tolerance_nm = 3e-4
    endpoint_shifts = [shifts[0], shifts[-1]]
    if max(endpoint_shifts) > tolerance_nm:
        raise ValidationError("PLUMED 自适应路径的固定端点超出对齐后的 PDB 舍入容差。")
    return {"final_path_step": steps, "interior_max_shift_nm": shifts[1:-1],
            "fixed_endpoint_max_shift_nm": endpoint_shifts,
            "interior_nodes_moved": sum(shift > tolerance_nm for shift in shifts[1:-1])}


def freeze_adaptive_path(_method, inputs, params, folder, _gmx, _command):
    bundle, files = read_bundle(inputs["sampling"], DataType.ADAPTIVE_PATH_RUN)
    metadata = bundle["metadata"]
    if metadata.get("method") != "adaptive_path_metad" or not params["frames_reviewed"]:
        raise ValidationError("请核对最终自适应路径后再将其冻结为固定参考。")
    out = folder / "path-reference.pdb"
    copyfile(files["adapted_path"], out)
    return {"path_reference": out}, {"topology_sha256": metadata["topology_sha256"],
        "milestones": metadata["path_milestones"], "source_step": metadata["final_path_step"],
        "time_semantics": "fixed_reference_from_adapted_path"}
