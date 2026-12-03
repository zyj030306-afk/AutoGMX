"""Analytic conical/cylindrical restraint built from core PLUMED actions."""

import math

import numpy as np

from .errors import ValidationError
from .research_plumed import _atom_list, _reference_records, _structure_atoms, finite_number, image_ligand, resolve_atom_selection
from .system_builder import read_index_atom_groups


def build_funnel(inputs, params, folder):
    if not params["geometry_reviewed"]:
        raise ValidationError("请核对受体参考系中的漏斗轴、配体周期像和模拟盒余量。")
    if 2 * params["pace"] > params["steps"]:
        raise ValidationError("漏斗采样至少需要两次 Gaussian 沉积。")
    if any(len(params[key]) != 3 for key in ("axis_start_nm", "axis_end_nm")):
        raise ValidationError("漏斗轴的起点和终点各需三个 nm 坐标。")
    points = [np.array([finite_number(value, key) for value in params[key]])
              for key in ("axis_start_nm", "axis_end_nm")]
    direction = points[1] - points[0]
    norm = np.linalg.norm(direction)
    if not math.isfinite(norm) or norm <= 1e-6:
        raise ValidationError("漏斗轴的两个点须分开。")
    if not params["z_min_nm"] < params["switch_nm"] < params["z_max_nm"]:
        raise ValidationError("锥柱交界必须位于两道轴向壁之间。")
    direction /= norm
    atoms = _structure_atoms(inputs["structure"])
    groups = read_index_atom_groups(inputs["index"])
    align = resolve_atom_selection(params["align_group"], groups, len(atoms))
    ligand = resolve_atom_selection(params["ligand_group"], groups, len(atoms))
    imaging = image_ligand(align, ligand, params["anchor_atom"])
    fit = np.array([(atoms[i-1].x, atoms[i-1].y, atoms[i-1].z) for i in align])
    if len(fit) < 3 or np.linalg.matrix_rank(fit - fit.mean(axis=0), tol=1e-5) < 2:
        raise ValidationError("漏斗轴对齐至少需要三个非共线原子。")

    reference = folder / "funnel-reference.pdb"
    reference.write_text("".join(_reference_records(atoms, ((i, 1, 1) for i in align))) + "END\n", encoding="ascii")
    origin = ",".join(f"{value:.16g}" for value in points[0])
    dot = "+".join(f"({value:.16g})*{symbol}" for value, symbol in zip(direction, "xyz"))
    slope = math.tan(math.radians(params["cone_angle_deg"]))
    radius, switch = params["radius_nm"], params["switch_nm"]
    deck = ["UNITS LENGTH=nm ENERGY=kj/mol TIME=ps", *imaging,
            f"FIT_TO_TEMPLATE REFERENCE={reference.name} TYPE=OPTIMAL NOPBC",
            f"lig: COM ATOMS={_atom_list(ligand)} NOPBC",
            f"origin: FIXEDATOM AT={origin}",
            "v: DISTANCE ATOMS=origin,lig COMPONENTS NOPBC",
            f"axial: CUSTOM ARG=v.x,v.y,v.z VAR=x,y,z FUNC={dot} PERIODIC=NO",
            "radial: CUSTOM ARG=v.x,v.y,v.z,axial VAR=x,y,z,s FUNC=sqrt(max(x*x+y*y+z*z-s*s,0)+1e-18) PERIODIC=NO",
            f"gap: CUSTOM ARG=radial,axial VAR=r,z FUNC=r-({radius})-({slope})*max(({switch})-z,0) PERIODIC=NO",
            f"cone: UPPER_WALLS ARG=gap AT=0 KAPPA={params['radial_kappa']} EXP=2 EPS=1",
            f"lo: LOWER_WALLS ARG=axial AT={params['z_min_nm']} KAPPA={params['axial_kappa']} EXP=2 EPS=1",
            f"hi: UPPER_WALLS ARG=axial AT={params['z_max_nm']} KAPPA={params['axial_kappa']} EXP=2 EPS=1",
            f"meta: METAD ARG=axial SIGMA={params['sigma_nm']} HEIGHT={params['height_kj_mol']} PACE={params['pace']} "
            f"TEMP={params['temperature_K']} BIASFACTOR={params['bias_factor']} FILE=HILLS",
            "PRINT ARG=axial,radial,gap,cone.bias,lo.bias,hi.bias,meta.bias "
            f"STRIDE={params['colvar_stride']} FMT=%.16g FILE=COLVAR"]
    return "\n".join(deck) + "\n", reference, {
        "cv_units": ["nm"], "walls_applied": True, "well_tempered": True, "axis_unit_vector": direction.tolist(),
        "temperature_K": params["temperature_K"], "radius_nm": radius, "switch_nm": switch,
        "z_min_nm": params["z_min_nm"], "z_max_nm": params["z_max_nm"], "radial_kappa": params["radial_kappa"],
        "restraint": "analytic_radial_kappa_times_squared_excess",
    }
