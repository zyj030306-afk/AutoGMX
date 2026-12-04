"""Single-topology alchemy with neutral pendant dummy atoms and matched environments."""

import csv
import math

from .errors import ValidationError
from .research_hybrid_topology import (
    _atom_types, _atoms, _context, _hybrid_ligand, _ligand_block, _one_block, _read_blocks,
)
from .research_neb import _gro_image


_DUMMY = "AGX_DUMMY"


def _ligand_layout(blocks, molecule, structure):
    ids, xyz, box = _gro_image(structure)
    definitions = {}
    active = None
    for section, rows in blocks:
        if section == "moleculetype":
            if len(rows) != 1 or len(rows[0]) != 2 or rows[0][0] in definitions:
                raise ValidationError("TOP 的分子定义无效。")
            active = rows[0][0]
        elif section == "atoms":
            if active is None or active in definitions or any(len(row) < 5 for row in rows):
                raise ValidationError("TOP 缺少可核对的分子原子定义。")
            definitions[active] = [(row[3].upper(), row[4]) for row in rows]
    cursor = 0
    ligand = None
    for row in _one_block(blocks, "molecules"):
        if len(row) != 2 or row[0] not in definitions or not row[1].isdigit():
            raise ValidationError("分子组成与 TOP 定义不匹配。")
        name, copies = row[0], int(row[1])
        size = len(definitions[name]) * copies
        if cursor + size > len(ids) or [item[1:] for item in ids[cursor:cursor+size]] != definitions[name] * copies:
            raise ValidationError("GRO 的原子名、残基名或顺序与端态 TOP 不符。")
        if name == molecule:
            ligand = slice(cursor, cursor + size)
        cursor += size
    if ligand is None or cursor != len(ids):
        raise ValidationError("GRO 的原子计数与端态 TOP 不符。")
    return ids, xyz, box, ligand


def _split_terminal_terms(blocks, atoms, common, index):
    """Extract only positive harmonic tethers to shared atoms for pendant ghosts."""
    core = [blocks[0]]
    leaves = {row[0] for key, row in atoms.items() if key not in common}
    bonds = {}
    valid = {row[0] for row in atoms.values()}
    for section, rows in blocks[1:]:
        if section not in {"atoms", "bonds", "angles", "dihedrals", "pairs", "exclusions", "constraints"}:
            raise ValidationError(f"末端原子拓扑不支持 [{section}]。")
        if section == "atoms":
            core.append((section, [row for row in rows if row[0] not in leaves]))
            continue
        arity = {"bonds": 2, "angles": 3, "dihedrals": 4, "pairs": 2, "constraints": 2}.get(section)
        kept = []
        for row in rows:
            members = set(row if arity is None else row[:arity])
            if not members <= valid:
                raise ValidationError(f"[{section}] 引用了不存在的配体原子。")
            touched = members & leaves
            if not touched:
                kept.append(row)
                continue
            if section != "bonds" or len(touched) != 1 or len(row) != 5 or row[2] != "1":
                raise ValidationError("增减原子仅可通过一条显式谐和键连接共同骨架，不能参与额外角、扭角或其他作用。")
            atom = next(iter(touched))
            try:
                length, force = map(float, row[3:])
            except ValueError as exc:
                raise ValidationError("末端谐和键长度和力常数须为有限正数。") from exc
            if atom in bonds or len(members) != 2 or not all(math.isfinite(x) and x > 0 for x in (length, force)):
                raise ValidationError("每个末端原子需要一条连接共同骨架的有效谐和键。")
            bonds[atom] = tuple(str(index[i]) for i in row[:2]) + row[2:]
        if kept:
            core.append((section, kept))
    if bonds.keys() != leaves:
        raise ValidationError("每个增减原子都必须有唯一的共同骨架锚点。")
    return core, bonds


def run_terminal_topology(_method, inputs, params, folder, _gmx, _command):
    if not params["endpoints_reviewed"]:
        raise ValidationError("请核对两端态的化学身份、共用原子名称、连续周期像和共同坐标系。")
    blocks_a, blocks_b = (_read_blocks(inputs[key]) for key in ("state_a", "state_b"))
    mol_a, mol_b = params["molecule_a"], params["molecule_b"]
    loc_a, loc_b = _ligand_block(blocks_a, mol_a), _ligand_block(blocks_b, mol_b)
    if _context(blocks_a, loc_a, mol_a) != _context(blocks_b, loc_b, mol_b):
        raise ValidationError("两端态须具有同样的非配体拓扑与分子布局。")
    if any(section in {"nonbond_params", "intermolecular_interactions", "implicit_genborn_params"} for section, _ in blocks_a):
        raise ValidationError("末端原子转换不支持自定义非键参数、分子间拓扑项或隐式溶剂。")
    types_a, types_b = _atom_types(blocks_a), _atom_types(blocks_b)
    if (_DUMMY in types_a.keys() | types_b.keys()
            or any(types_a[key] != types_b[key] for key in types_a.keys() & types_b.keys())):
        raise ValidationError("端态有冲突的同名原子类型或保留的 dummy 类型名。")
    lig_a, lig_b = blocks_a[loc_a], blocks_b[loc_b]
    for top in (lig_a, lig_b):
        if len(dict(top)) != len(top):
            raise ValidationError("配体不得重复定义拓扑段。")
    atoms_a, atoms_b = _atoms(lig_a), _atoms(lig_b)
    common = atoms_a.keys() & atoms_b.keys()
    if not common or atoms_a.keys() == atoms_b.keys():
        raise ValidationError("末端转换需要共同骨架和至少一个仅出现在单侧的原子。")
    if len({(key[0], row[3]) for atoms in (atoms_a, atoms_b) for key, row in atoms.items()}) != 1:
        raise ValidationError("当前末端转换要求两端使用同一个配体残基名和编号。")
    defaults = _one_block(blocks_a, "defaults")
    if len(defaults) != 1 or defaults[0][:2] not in {("1", "1"), ("1", "2"), ("1", "3")}:
        raise ValidationError("末端转换需要标准 Lennard-Jones 力场与支持的组合规则。")
    for key in common:
        a, b = atoms_a[key], atoms_b[key]
        if a[1] != b[1] or a[3] != b[3] or tuple(map(float, a[6:])) != tuple(map(float, b[6:])):
            raise ValidationError("共同骨架的原子类型、残基名、质量和电荷必须一致。")
    for atoms, types in ((atoms_a, types_a), (atoms_b, types_b)):
        if any(row[1] not in types for row in atoms.values()):
            raise ValidationError("端态含未定义的配体原子类型。")
        if any(float(row[6]) != 0.0 for key, row in atoms.items() if key not in common):
            raise ValidationError("增减的末端原子须为电荷严格等于零的普通原子。")
    keys = [*atoms_a, *(key for key in atoms_b if key not in common)]
    ids_by_key = {key: i for i, key in enumerate(keys, 1)}
    index_a, index_b = ({row[0]: ids_by_key[key] for key, row in atoms.items()} for atoms in (atoms_a, atoms_b))
    core_a, dummy_a = _split_terminal_terms(lig_a, atoms_a, common, index_a)
    core_b, dummy_b = _split_terminal_terms(lig_b, atoms_b, common, index_b)
    core = _hybrid_ligand(core_a, core_b, index_a, index_b, set())

    union = []
    for key in keys:
        a, b = atoms_a.get(key), atoms_b.get(key)
        present = a or b
        row = (str(ids_by_key[key]), *present[1:])
        if a is None:
            row = (row[0], _DUMMY, *row[2:6], "0", row[7], b[1], b[6], b[7])
        elif b is None:
            row = (*row, _DUMMY, "0", a[7])
        union.append(row)
    extra_bonds = [(*row, *row[3:]) for row in (*dummy_a.values(), *dummy_b.values())]
    prepared = [(section, union if section == "atoms" else [*rows, *extra_bonds] if section == "bonds" else rows)
                for section, rows in core]
    if not any(section == "bonds" for section, _ in prepared):
        atoms_section = next(i for i, (section, _) in enumerate(prepared) if section == "atoms")
        prepared.insert(atoms_section+1, ("bonds", extra_bonds))

    _, xyz_a, box_a, pos_a = _ligand_layout(blocks_a, mol_a, inputs["structure_a"])
    _, xyz_b, box_b, pos_b = _ligand_layout(blocks_b, mol_b, inputs["structure_b"])
    if box_a != box_b or pos_a.start != pos_b.start:
        raise ValidationError("两端 GRO 须在同一正交盒及分子布局中。")
    rows_a = inputs["structure_a"].read_text(encoding="utf-8-sig").splitlines()
    rows_b = inputs["structure_b"].read_text(encoding="utf-8-sig").splitlines()
    coordinates = list(rows_a[2:pos_a.stop+2])
    for key in keys[len(atoms_a):]:
        b = atoms_b[key]
        bond = dummy_b[b[0]]
        uid = ids_by_key[key]
        other_id = int(bond[0] if int(bond[1]) == uid else bond[1])
        core_key = keys[other_id-1]
        anchor_a = xyz_a[pos_a.start + int(atoms_a[core_key][0])-1]
        anchor_b = xyz_b[pos_b.start + int(atoms_b[core_key][0])-1]
        terminal = xyz_b[pos_b.start + int(b[0])-1]
        offset = terminal - anchor_b
        if any(abs(value) >= length/2 for value, length in zip(offset, box_b)):
            raise ValidationError("末端原子与锚点跨越半个盒长，请核对周期像。")
        xyz = [f"{value:8.3f}" for value in anchor_a + offset]
        if any(len(value) != 8 for value in xyz):
            raise ValidationError("新增原子坐标超出 GRO 定宽范围。")
        # Use the existing A-state residue of the matched tether atom where possible.
        residue_a = rows_a[pos_a.start+int(atoms_a[core_key][0])+1][:5]
        label_b = rows_b[pos_b.start+int(b[0])+1][5:15]
        coordinates.append(residue_a + label_b + "    0" + "".join(xyz))
    coordinates.extend(rows_a[pos_a.stop+2:-1])
    gro = folder / "union.gro"
    if any(len(line) not in {44, 68} for line in coordinates):
        raise ValidationError("端态要求标准 8.3 位宽的 GRO 坐标。")
    gro.write_text("Union topology coordinates\n" + str(len(coordinates)) + "\n" + "".join(
        f"{line[:15]}{i % 100000:5d}{line[20:44]}\n" for i, line in enumerate(coordinates, 1)) + rows_a[-1] + "\n",
        encoding="utf-8")
    index_file = folder / "union.ndx"
    with index_file.open("w", encoding="ascii") as handle:
        for label, first, last in (("System", 1, len(coordinates)), ("Ligand", pos_a.start+1, pos_a.start+len(union))):
            handle.write(f"[ {label} ]\n")
            for i in range(first, last+1, 15):
                handle.write(" ".join(map(str, range(i, min(i+15, last+1)))) + "\n")
    blocks_a[loc_a] = prepared
    _one_block(blocks_a, "atomtypes").extend([*(row for key, row in types_b.items() if key not in types_a),
                                            (_DUMMY, "1.0", "0.0", "A", "0.0", "0.0")])
    top = folder / "hybrid.top"
    with top.open("w", encoding="utf-8") as handle:
        for section, rows in blocks_a:
            handle.write(f"[ {section} ]\n")
            handle.writelines(" ".join(row) + "\n" for row in rows)
            handle.write("\n")
    mapping = folder / "atom-mapping.csv"
    with mapping.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["union_ligand_atom", "state_a_ligand_atom", "state_b_ligand_atom", "residue", "atom"])
        writer.writerows((ids_by_key[key], atoms_a.get(key, ("",))[0], atoms_b.get(key, ("",))[0], *key) for key in keys)
    return {"topology": top, "structure": gro, "index": index_file, "mapping": mapping}, {
        "scope": "neutral_terminal_atoms_with_constant_dummy_tethers", "molecules": [mol_a, mol_b],
        "common_atoms": len(common), "added_atoms": len(dummy_b), "removed_atoms": len(dummy_a),
        "net_charge_change_e": 0.0, "dummy_bonding": "one_identical_harmonic_tether_in_both_endpoints",
    }
