"""Build a conservative GROMACS A/B topology from two prepared endpoints."""

import csv
import math
import re

from analysis.provenance import hash_file_sha256

from .errors import ValidationError


# Explicit forms for which GROMACS accepts a second, same-sized parameter set.
_BONDED = {"bonds": (2, {1: 2, 2: 2, 3: 3, 6: 2}), "angles": (3, {1: 2, 2: 2, 5: 4}),
           "dihedrals": (4, {1: 3, 2: 2, 3: 6, 4: 3, 9: 3}), "pairs": (2, {1: 2}),
           "constraints": (2, {1: 1, 2: 1})}


def _read_blocks(path):
    blocks = []
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.partition(";")[0].strip()
        if not line:
            continue
        header = re.fullmatch(r"\[\s*([a-z_][a-z_0-9]*)\s*\]", line, re.I | re.ASCII)
        if header:
            blocks.append((header[1].lower(), []))
        elif not blocks or line.startswith("#"):
            raise ValidationError("端态需使用 grompp -pp 展开的完整 TOP，移除预处理指令。")
        else:
            blocks[-1][1].append(tuple(line.split()))
    return blocks


def _one_block(blocks, name):
    occurrences = [rows for section, rows in blocks if section == name]
    if len(occurrences) != 1 or not occurrences[0]:
        raise ValidationError(f"TOP 需要一个非空 [{name}] 段。")
    return occurrences[0]


def _ligand_block(blocks, name):
    start = [i for i, (section, rows) in enumerate(blocks) if section == "moleculetype" and
             len(rows) == 1 and len(rows[0]) == 2 and rows[0][0] == name]
    if len(start) != 1:
        raise ValidationError(f"TOP 需要唯一的配体 moleculetype {name!r}。")
    begin = start[0]
    end = next((i for i in range(begin + 1, len(blocks)) if blocks[i][0] in {"moleculetype", "system"}), len(blocks))
    composition = _one_block(blocks, "molecules")
    if [row for row in composition if row[0] == name] != [(name, "1")]:
        raise ValidationError("自动 A/B 拓扑仅支持体系内恰有一份待变换的配体。")
    return slice(begin, end)


def _context(blocks, location, molecule):
    context = blocks[:location.start] + blocks[location.stop:]
    result = []
    for section, rows in context:
        if section in {"system", "atomtypes"}:
            continue
        if section == "molecules":
            rows = [("<ligand>", *row[1:]) if row[0] == molecule else row for row in rows]
        result.append((section, rows))
    return result


def _atom_types(blocks):
    rows = _one_block(blocks, "atomtypes")
    types = {row[0]: row for row in rows}
    if len(types) != len(rows):
        raise ValidationError("每个端态的原子类型定义必须唯一。")
    return types


def _atoms(blocks):
    rows = _one_block(blocks, "atoms")
    indexed = {}
    for ordinal, row in enumerate(rows, 1):
        if len(row) != 8 or row[0] != str(ordinal):
            raise ValidationError("配体的 [ atoms ] 需要连续编号，以及显式 A 态电荷和质量。")
        try:
            residue = int(row[2])
            charge, mass = map(float, row[6:8])
        except ValueError as exc:
            raise ValidationError("配体原子的残基编号、电荷和质量须为数值。") from exc
        key = residue, row[4]
        if key in indexed or not (math.isfinite(charge) and math.isfinite(mass) and mass > 0):
            raise ValidationError("配体的残基序号和原子名须唯一，电荷和正质量须为有限数。")
        indexed[key] = row
    return indexed


def _interaction_key(section, row, atom_map):
    if section == "exclusions":
        if len(row) < 2:
            raise ValidationError("配体排除表缺少原子对。")
        return atom_map[row[0]], sorted(atom_map[i] for i in row[1:])
    arity, forms = _BONDED[section]
    if len(row) <= arity:
        raise ValidationError(f"[{section}] 缺少原子编号或函数。")
    ids = tuple(atom_map[i] for i in row[:arity])
    if section in {"bonds", "pairs", "constraints"}:
        ids = tuple(sorted(ids))
    function = int(row[arity])
    if function not in forms:
        raise ValidationError(f"固定骨架转换暂不支持 [{section}] 函数 {function}。")
    values = tuple(float(x) for x in row[arity + 1:])
    if len(values) not in (0, forms[function]) or not all(map(math.isfinite, values)):
        raise ValidationError(f"[{section}] 需要单一端态且函数参数数目正确。")
    return ids, function, values


def _hybrid_ligand(ligand_a, ligand_b, index_a, index_b, changed_types):
    if ligand_a[0][1][0][1:] != ligand_b[0][1][0][1:]:
        raise ValidationError("两个端态的配体 nrexcl 必须相同。")
    sections_a, sections_b = dict(ligand_a[1:]), dict(ligand_b[1:])
    supported = set(_BONDED) | {"atoms", "exclusions"}
    if (sections_a.keys() != sections_b.keys() or sections_a.keys() - supported or
            len(sections_a) != len(ligand_a) - 1 or len(sections_b) != len(ligand_b) - 1):
        raise ValidationError("配体的两份 TOP 需具有相同且受支持的拓扑段。")
    result = [ligand_a[0]]
    for section, rows in ligand_a[1:]:
        if section == "atoms":
            result.append((section, rows))
            continue
        try:
            a = [_interaction_key(section, row, index_a) for row in rows]
            b = [_interaction_key(section, row, index_b) for row in sections_b[section]]
        except (KeyError, ValueError) as exc:
            raise ValidationError(f"[{section}] 中含未知的配体原子或非数值函数参数。") from exc
        if sorted(a) != sorted(b):
            raise ValidationError(f"两个端态的 [{section}] 在映射后必须相同。")
        if section not in {"exclusions", "constraints"}:
            arity = _BONDED[section][0]
            amended = []
            for row, (ids, _, values) in zip(rows, a):
                affected = bool(changed_types.intersection(ids))
                if affected and not values and section != "pairs":
                    raise ValidationError(f"原子类型变化时需显式列出 [{section}] 的不变键合参数。")
                amended.append((*row, *row[arity + 1:]) if affected and values else row)
            rows = amended
        elif section == "constraints" and any(changed_types.intersection(ids) for ids, _, _ in a):
            raise ValidationError("受约束原子的原子类型变化需要人工构建并验证拓扑。")
        result.append((section, rows))
    return result


def run_hybrid_topology(_method, inputs, params, folder, _gmx, _command):
    blocks_a, blocks_b = (_read_blocks(inputs[key]) for key in ("state_a", "state_b"))
    mol_a, mol_b = params["molecule_a"], params["molecule_b"]
    loc_a, loc_b = _ligand_block(blocks_a, mol_a), _ligand_block(blocks_b, mol_b)
    if _context(blocks_a, loc_a, mol_a) != _context(blocks_b, loc_b, mol_b):
        raise ValidationError("两份端态的非配体拓扑、作用项及分子构成必须一致。")
    types_a, types_b = _atom_types(blocks_a), _atom_types(blocks_b)
    if any(types_a[key] != types_b[key] for key in types_a.keys() & types_b.keys()):
        raise ValidationError("同名类型参数不同。请在相应端态使用不同的类型名。")

    atoms_a, atoms_b = _atoms(blocks_a[loc_a]), _atoms(blocks_b[loc_b])
    if atoms_a.keys() != atoms_b.keys():
        raise ValidationError("两个端态需有相同的配体残基序号和唯一原子名称。")
    index_a = {row[0]: int(row[0]) for row in atoms_a.values()}
    index_b = {atoms_b[key][0]: int(row[0]) for key, row in atoms_a.items()}
    combined_atoms, mapping, changed_types, delta = [], [], set(), []
    for key, a in atoms_a.items():
        b = atoms_b[key]
        if float(a[7]) != float(b[7]) or a[1] not in types_a or b[1] not in types_b:
            raise ValidationError("同一原子的 A/B 质量须相等，且两侧类型均须在各自端态定义。")
        change = float(b[6]) - float(a[6])
        delta.append(change)
        if b[1] != a[1]:
            changed_types.add(int(a[0]))
        combined_atoms.append((*a, b[1], b[6], a[7]) if b[1] != a[1] or change else a)
        mapping.append((a[0], b[0], key[0], key[1], a[1], b[1], a[6], b[6]))
    if not changed_types and not any(delta):
        raise ValidationError("两个端态的配体原子类型和电荷完全一致。")
    net_change = math.fsum(delta)
    if abs(net_change) > 1e-6 and not params["allow_charge_change"]:
        raise ValidationError("端态的净电荷发生改变。只有选定适用的净电荷修正方案后才可启用此变换。")
    ligand = _hybrid_ligand(blocks_a[loc_a], blocks_b[loc_b], index_a, index_b, changed_types)
    result = [(section, combined_atoms if section == "atoms" else rows) for section, rows in ligand]
    blocks_a[loc_a] = result
    _one_block(blocks_a, "atomtypes").extend(row for key, row in types_b.items() if key not in types_a)

    top = folder / "hybrid.top"
    with top.open("w", encoding="utf-8") as stream:
        for section, rows in blocks_a:
            stream.write(f"[ {section} ]\n")
            stream.writelines(" ".join(row) + "\n" for row in rows)
            stream.write("\n")
    table = folder / "atom-mapping.csv"
    with table.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["atom_a", "atom_b", "ligand_residue_number", "atom_name", "type_a", "type_b", "charge_a", "charge_b"])
        writer.writerows(mapping)
    return {"topology": top, "mapping": table}, {"molecules": [mol_a, mol_b], "atoms": len(mapping),
            "topology_a_sha256": hash_file_sha256(inputs["state_a"]), "topology_b_sha256": hash_file_sha256(inputs["state_b"]),
            "net_charge_change_e": net_change, "scope": "fixed_bonded_skeleton_and_mass"}
