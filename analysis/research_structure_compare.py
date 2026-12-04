"""Compare two atom-matched conformations in a shared receptor frame."""

import csv

import numpy as np
from scipy.spatial import cKDTree

from workflow.errors import ValidationError
from workflow.research_plumed import _structure_atoms

from .research_spatial import selected_group, structure_universe
from .research_spatial_plot import _plotly, _write_view
from .research_vmd import comparison_scene
from .residue_dynamics import kabsch_transform
from .residue_interactions import _normalized_element


def _displacements(reference, aligned):
    return np.linalg.norm(reference - aligned, axis=1)


def _rmsd(displacements):
    return float(np.sqrt(np.mean(displacements ** 2)))


def run_structure_compare(_method, inputs, params, folder, _gmx, command):
    if not params["mapping_reviewed"]:
        raise ValidationError("请确认两份结构的原子映射、化学状态以及受体和配体的周期拼合。")
    start, target = (inputs[key] for key in ("reference", "target"))
    both_pdb = start.suffix.casefold() == target.suffix.casefold() == ".pdb"
    signatures = [
        [(atom.resid, atom.resname, atom.name, atom.chain if both_pdb else None)
         for atom in _structure_atoms(path)]
        for path in (start, target)
    ]
    if signatures[0] != signatures[1]:
        raise ValidationError("参考与目标结构的全体系原子顺序、名称、残基或链编号不一致。")
    reference = structure_universe(start)
    mobile = structure_universe(target)
    if len(reference.atoms) != len(signatures[0]) or len(mobile.atoms) != len(signatures[1]):
        raise ValidationError("结构解析得到的原子数量不一致。")
    a, b = (structure.atoms.positions.astype(float) / 10 for structure in (reference, mobile))
    if not np.isfinite(a).all() or not np.isfinite(b).all():
        raise ValidationError("参考或目标结构含无效坐标。")
    fit = selected_group(reference, inputs["index"], params["fit_group"]).indices
    measured = selected_group(reference, inputs["index"], params["measure_group"])
    rotation, translation = kabsch_transform(b[fit], a[fit])
    aligned = b @ rotation + translation
    changes = _displacements(a, aligned)
    atoms_csv = folder / "atom-displacements.csv"
    with atoms_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["atom_number", "residue_index", "residue_id", "residue_name", "atom_name", "displacement_nm"])
        writer.writerows((atom.index + 1, atom.resindex + 1, atom.resid, atom.resname, atom.name, changes[atom.index])
                         for atom in measured)
    files = {"atom_displacements": atoms_csv}
    metrics = {"atom_count": len(a), "fit_rmsd_nm": _rmsd(changes[fit]),
               "measure_rmsd_nm": _rmsd(changes[measured.indices]), "measured_atoms": len(measured)}

    if params["ligand_group"] != "none":
        ligand = selected_group(reference, inputs["index"], params["ligand_group"])
        receptor = selected_group(reference, inputs["index"], params["receptor_group"])
        if np.intersect1d(receptor.indices, ligand.indices).size or np.intersect1d(fit, ligand.indices).size:
            raise ValidationError("配体组须与受体组和拟合组互不重叠。")
        metrics["ligand_rmsd_nm"] = _rmsd(changes[ligand.indices])
        threshold = params["contact_cutoff_nm"]
        before, after = (cKDTree(coords[ligand.indices]).query(coords[receptor.indices])[0] for coords in (a, aligned))
        residues, groups = np.unique(receptor.resindices, return_inverse=True)
        minima = np.full((2, len(residues)), np.inf)
        np.minimum.at(minima[0], groups, before)
        np.minimum.at(minima[1], groups, after)
        contact_states = {(True, False): "lost", (False, True): "gained", (True, True): "retained"}
        counts = dict.fromkeys(contact_states.values(), 0)
        contacts_csv = files["residue_contacts"] = folder / "ligand-contacts.csv"
        with contacts_csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["residue_index", "residue_id", "residue_name", "reference_nm", "target_nm", "contact"])
            for ri, (prev, current) in zip(residues, minima.T):
                state = contact_states.get((prev <= threshold, current <= threshold), "absent")
                residue = reference.residues[ri]
                writer.writerow([ri + 1, residue.resid, residue.resname, prev, current, state])
                if state in counts:
                    counts[state] += 1
        metrics.update(ligand_contacts=counts, contact_cutoff_nm=threshold)

    display = np.asarray([_normalized_element(element, name) != "H" for element, name in zip(
        getattr(reference.atoms, "elements", [None] * len(a)), reference.atoms.names,
    )])
    if not display.any():
        display[:] = True
    figure = _plotly().Figure()
    for label, coords, color in (("参考构象", a, "#24628a"), ("目标构象 · 已叠合", aligned, "#da6841")):
        figure.add_scatter3d(x=coords[display, 0], y=coords[display, 1], z=coords[display, 2], mode="markers",
                             name=label, opacity=.75, marker={"color": color, "size": 3},
                             customdata=(np.flatnonzero(display) + 1).tolist(),
                             hovertemplate="全体系原子 %{customdata}<extra>%{fullData.name}</extra>")
    command.runner.raise_if_cancelled()
    mobile.atoms.positions = aligned * 10
    files.update(comparison_scene(folder, start, mobile.atoms, target.suffix.casefold()))
    files.update(_write_view(figure, "构象叠合", folder, command))
    return files, {"quantity": "receptor_aligned_structure_comparison", **metrics,
                   "distance_semantics": "Cartesian distances for reconstructed molecular images"}
