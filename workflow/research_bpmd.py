"""PLUMED pose-stability sampling with receptor-aligned ligand RMSD."""

from .errors import ValidationError
from .research_plumed import (
    _atom_list, _plumed_table, _structure_atoms, _target_reference, image_ligand, resolve_atom_selection,
)
from .research_plumed_repeats import run_plumed_repeats
from .system_builder import read_index_atom_groups


def run_bpmd(_method, inputs, params, folder, gmx, command):
    if params["steps"] < 2 * params["pace"] or params["colvar_stride"] > params["steps"]:
        raise ValidationError("BPMD 的步数须覆盖至少两次沉积和可分析的 COLVAR 输出。")
    atoms = _structure_atoms(inputs["structure"])
    groups = read_index_atom_groups(inputs["index"])
    align = resolve_atom_selection(params["align_group"], groups, len(atoms))
    ligand = resolve_atom_selection(params["measure_group"], groups, len(atoms))
    ligand_set = set(ligand)
    imaging = image_ligand(align, ligand, params["anchor_atom"])
    reference = folder / "pose-reference.pdb"
    _target_reference(inputs["structure"], inputs.get("reference", inputs["structure"]), inputs["index"],
                      params, reference)
    lines = ["UNITS LENGTH=nm ENERGY=kj/mol TIME=ps",
             *imaging,
             "pose: RMSD REFERENCE=../pose-reference.pdb TYPE=OPTIMAL NOPBC",
             f"meta: METAD ARG=pose SIGMA={params['sigma_nm']} HEIGHT={params['height_kj_mol']} "
             f"PACE={params['pace']} FILE=HILLS"]

    contacts = params["contacts"]
    if len(contacts) > 128:
        raise ValidationError("每个 Pose 支持至多 128 项接触或氢键候选。")
    descriptors, columns, seen = [], ["pose", "meta.bias"], set()
    for i, row in enumerate(contacts, 1):
        if not isinstance(row, dict) or set(row) != {"kind", "atoms"} or row["kind"] not in ("contact", "hbond"):
            raise ValidationError("BPMD 接触需填写 kind=contact 或 hbond，以及原子编号列表。")
        hydrogen = row["kind"] == "hbond"
        if not isinstance(row["atoms"], list):
            raise ValidationError("接触原子必须是明确的 1-based 原子编号列表。")
        ids = resolve_atom_selection(row["atoms"], groups, len(atoms))
        if len(ids) != (3 if hydrogen else 2):
            raise ValidationError("接触使用 [受体,配体] 两原子。氢键使用 [供体,氢,受体] 三原子。")
        first, *_, last = ids
        if (first in ligand_set) == (last in ligand_set):
            raise ValidationError("接触或氢键的重原子端点须分属受体及所选配体组。")
        key = (row["kind"], tuple(ids) if hydrogen else tuple(sorted(ids)))
        if key in seen:
            raise ValidationError("BPMD 接触列表中存在重复条目。")
        seen.add(key)
        distance = f"d{i}"
        lines.append(f"{distance}: DISTANCE ATOMS={first},{last}")
        columns.append(distance)
        descriptor = {"kind": row["kind"], "atoms": ids, "distance": distance}
        if hydrogen:
            angle = f"a{i}"
            lines.append(f"{angle}: ANGLE ATOMS={_atom_list(ids)}")
            columns.append(angle)
            descriptor["angle"] = angle
        descriptors.append(descriptor)
    lines.append(f"PRINT ARG={','.join(columns)} STRIDE={params['colvar_stride']} FILE=COLVAR FMT=%.16g")
    deck = "\n".join(lines) + "\n"
    files, colvars, seeds = {"pose_reference": reference}, [], []
    for prefix, native, dt, velocity, dynamics in run_plumed_repeats(inputs, params, folder, gmx, command, deck,
                                                                   references=(reference,)):
        fields, _ = _plumed_table(native["colvar"])
        if not set(columns).issubset(fields):
            raise ValidationError("PLUMED 未输出完整的 Pose RMSD、接触和氢键数据。")
        _plumed_table(native["hills"])
        files.update({f"{prefix}/{role}": path for role, path in native.items()})
        colvars.append(f"{prefix}/colvar")
        seeds.append([velocity, dynamics])
    return files, {"pose_label": params["pose_label"], "time_step_ps": dt, "colvar_roles": colvars,
                   "replicate_seeds": seeds, "contacts": descriptors, "time_semantics": "biased_or_driven",
                   "interpretation": "Independent pose perturbations using standard MetaD on receptor-fitted ligand RMSD."}
