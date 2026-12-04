"""Prepare an explicit six-coordinate Boresch restraint from a mapped complex."""

import csv
import math
from collections import defaultdict
from itertools import permutations

import numpy as np

from .errors import ValidationError
from .research_hybrid_topology import _ligand_block, _one_block, _read_blocks
from .research_neb import _gro_image


def _angle(a, b, c):
    left, right = a - b, c - b
    return math.degrees(math.atan2(np.linalg.norm(np.cross(left, right)), np.dot(left, right)))


def _dihedral(a, b, c, d):
    axis = c - b
    axis /= np.linalg.norm(axis)
    left, right = a - b, d - c
    v = left - np.dot(left, axis) * axis
    w = right - np.dot(right, axis) * axis
    return math.degrees(math.atan2(np.dot(np.cross(axis, v), w), np.dot(v, w)))


def _geometry(xyz, box, prot, lig):
    sequence = xyz[np.array([*reversed(prot), *lig]) - 1]
    diffs = np.diff(sequence, axis=0)
    if np.any(np.abs(diffs) >= np.asarray(box) / 2) or np.any(np.linalg.norm(diffs, axis=1) <= 1e-5):
        return None
    angles = [_angle(*sequence[i:i+3]) for i in range(4)]
    if min(angles) < 15 or max(angles) > 165:
        return None
    return sequence, angles


def _choose_anchors(xyz, box, groups, network, distance_min, distance_max):
    from scipy.spatial import cKDTree

    def chains(group):
        group = set(group)
        paths = defaultdict(list)
        for middle in sorted(group):
            for first, last in permutations(sorted(network[middle] & group), 2):
                paths[first].append((first, middle, last))
        return paths

    if distance_max <= distance_min:
        raise ValidationError("自动锚点的距离上限必须大于下限。")
    receptor, ligand = map(chains, groups)
    if not receptor or not ligand:
        raise ValidationError("两个候选组均需要具有连续共价键的三个重原子。")
    p_ids = sorted(receptor)
    tree = cKDTree(xyz[np.asarray(p_ids) - 1])
    best = None
    for l1, ligand_paths in sorted(ligand.items()):
        for i in sorted(tree.query_ball_point(xyz[l1-1], distance_max)):
            p1 = p_ids[i]
            distance = math.dist(xyz[l1-1], xyz[p1-1])
            if distance < distance_min:
                continue
            for prot in receptor[p1]:
                for lig in ligand_paths:
                    geometry = _geometry(xyz, box, prot, lig)
                    if geometry is None:
                        continue
                    _, angles = geometry
                    margin = min(min(angle, 180 - angle) for angle in angles)
                    key = (-margin, distance, prot, lig)
                    if best is None or key < best:
                        best = key
    if best is None:
        raise ValidationError("指定候选组和距离范围内没有满足角度及周期像要求的 Boresch 锚点。")
    return list(best[2]), list(best[3])


def run_boresch_topology(_method, inputs, params, folder, _gmx, _command):
    if not params["anchors_reviewed"]:
        raise ValidationError("请核对锚点的原子对应、周期像和几何稳定性。")
    ids, xyz, box = _gro_image(inputs["structure"])
    auto = params["anchor_mode"] == "covalent_geometry"
    if auto:
        from .system_builder import read_index_atom_groups

        if "index" not in inputs or params["receptor_atoms"] or params["ligand_atoms"]:
            raise ValidationError("自动选点需要 NDX 候选组，手填锚点列表应为空。")
        groups = read_index_atom_groups(inputs["index"])
        prot, lig = (groups.get(params[key], []) for key in ("receptor_group", "ligand_group"))
    else:
        prot, lig = params["receptor_atoms"], params["ligand_atoms"]
        if len(prot) != 3 or len(lig) != 3:
            raise ValidationError("受体和配体各需 3 个不同的全局原子编号。")
    anchors = [*prot, *lig]
    if (not prot or not lig or any(type(i) is not int or not 1 <= i <= len(ids) for i in anchors)
            or len(set(anchors)) != len(anchors)):
        raise ValidationError("两个锚点组选区须非空、互不重叠，且使用有效且不重复的全局编号。")
    blocks = _read_blocks(inputs["topology"])
    name = params["ligand_molecule"]
    _ligand_block(blocks, name)
    if (any(section == "intermolecular_interactions" for section, _ in blocks)
            or any(len(atom) != 8 for section, rows in blocks if section == "atoms" for atom in rows)):
        raise ValidationError("请提供未附加分子间约束且显式列出电荷和质量的单态展开 TOP。")
    molecules, bonds = {}, defaultdict(list)
    active = None
    for section, content in blocks:
        if section == "moleculetype":
            if len(content) != 1 or len(content[0]) != 2 or content[0][0] in molecules:
                raise ValidationError("TOP 的分子类型定义无效或重复。")
            active = content[0][0]
        elif section == "atoms":
            if not active or active in molecules or not content:
                raise ValidationError("TOP 的分子原子定义无效或重复。")
            molecules[active] = content
        elif auto and section == "bonds" and active:
            allowed = {"1", "2", "3", "4"}
            bonds[active].extend((int(row[0]), int(row[1])) for row in content
                                 if len(row) >= 3 and row[2] in allowed and row[0].isdigit() and row[1].isdigit())
    expected_names, assigned, ligand_group = [], {}, set()
    network, heavy = defaultdict(set), set()
    anchor_set = set(anchors)
    for row in _one_block(blocks, "molecules"):
        if len(row) != 2 or row[0] not in molecules or not row[1].isdigit():
            raise ValidationError("TOP 的分子组成无效。")
        name_in_top, count = row[0], int(row[1])
        if len(expected_names) + count * len(molecules[name_in_top]) > len(ids):
            raise ValidationError("TOP 原子总数超过输入坐标。")
        for _ in range(count):
            start = len(expected_names) + 1
            atoms = molecules[name_in_top]
            expected_names.extend(atom[4] for atom in atoms)
            for i in range(start, len(expected_names) + 1):
                if i not in anchor_set:
                    continue
                assigned[i] = start
                if name_in_top == name:
                    ligand_group.add(i)
                if auto:
                    try:
                        mass = float(atoms[i - start][7])
                    except ValueError as exc:
                        raise ValidationError("自动锚点需要有限的显式原子质量。") from exc
                    if math.isfinite(mass) and mass > 4.5:
                        heavy.add(i)
            if auto:
                for a, b in bonds[name_in_top]:
                    i, j = start + a - 1, start + b - 1
                    if 1 <= a <= len(atoms) and 1 <= b <= len(atoms) and i in heavy and j in heavy:
                        network[i].add(j)
                        network[j].add(i)
    if ([atom[2] for atom in ids] != expected_names or ligand_group != set(lig)
            or len({assigned[i] for i in prot}) != 1):
        raise ValidationError("坐标必须匹配 TOP 原子顺序。配体锚点须属于指定配体，受体锚点须位于同一其他分子。")
    if auto:
        prot, lig = _choose_anchors(xyz, box, (set(prot) & heavy, set(lig) & heavy), network,
                                   params["anchor_distance_min_nm"], params["anchor_distance_max_nm"])
    geometry = _geometry(xyz, box, prot, lig)
    if geometry is None:
        raise ValidationError("Boresch 链需使用连续周期像，且四个相邻夹角须处于 15–165 度。")
    sequence, angles = geometry
    p1, p2, p3 = prot
    l1, l2, l3 = lig
    rows = [
        ("bonds", (p1, l1), 6, math.dist(sequence[2], sequence[3]), params["k_distance"]),
        ("angles", (p2, p1, l1), 1, angles[1], params["k_angle_1"]),
        ("angles", (p1, l1, l2), 1, angles[2], params["k_angle_2"]),
    ]
    triples = ((p3, p2, p1, l1), (p2, p1, l1, l2), (p1, l1, l2, l3))
    rows.extend(("dihedrals", indices, 2, _dihedral(*sequence[i:i+4]), params[f"k_torsion_{i+1}"])
                for i, indices in enumerate(triples))
    files = {}
    for attach, label in ((True, "attach_topology"), (False, "restrained_topology")):
        top = folder / (label + ".top")
        top.write_bytes(inputs["topology"].read_bytes())
        with top.open("a", encoding="utf-8") as handle:
            handle.write("\n[ intermolecular_interactions ]\n")
            section = ""
            for current, indices, function, center, k in rows:
                if section != current:
                    section = current
                    handle.write(f"\n[ {section} ]\n")
                key = " ".join(map(str, indices))
                handle.write(f"{key} {function} {center:.12g} {0 if attach else k:.12g} {center:.12g} {k:.12g}\n")
        files[label] = top
    table = folder / "boresch-restraints.csv"
    with table.open("w", encoding="ascii", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["kind", "atoms", "center", "center_unit", "force_constant", "force_constant_unit"])
        for section, indices, _, center, k in rows:
            distance = section == "bonds"
            writer.writerow([section, " ".join(map(str, indices)), center, "nm" if distance else "deg", k,
                             "kJ/mol/nm^2" if distance else "kJ/mol/rad^2"])
    files["restraints"] = table
    return files, {"distance_nm": rows[0][3], "angle_1_deg": angles[1], "angle_2_deg": angles[2],
                   "torsions_deg": [row[3] for row in rows[3:]], "ligand_molecule": name,
                   "receptor_atoms": prot, "ligand_atoms": lig, "anchor_mode": params["anchor_mode"],
                   "force_constants": [row[-1] for row in rows], "attach_alchemical_axis": "fep"}
