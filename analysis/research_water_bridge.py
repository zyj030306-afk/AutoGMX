"""Single-water bridges from explicit donor bonds and periodic H-bond geometry."""

import csv
from collections import Counter

import numpy as np

from workflow.errors import ValidationError

from .research_spatial import selected_frames, selected_group, structure_universe
from .research_water import periodic_box
from .residue_interactions import _normalized_element


def _site(universe, index, params, suffix, elements, water_atoms):
    group = selected_group(universe, index, params[f"site_{suffix}_group"])
    members = set(group.indices)
    if members & water_atoms:
        raise ValidationError("两端位点的原子组必须与所选水分子分开。")
    donors = []
    for pair in params[f"donor_bonds_{suffix}"]:
        if not isinstance(pair, list) or len(pair) != 2 or any(type(i) is not int or i-1 not in members for i in pair):
            raise ValidationError(f"位点 {suffix.upper()} 的供体键必须填写组内的 [重原子编号, 氢编号]。")
        d, h = (i-1 for i in pair)
        if elements[d] not in {"N", "O", "S"} or elements[h] != "H":
            raise ValidationError("供体重原子需要 N、O 或 S，第二个原子需要显式氢。")
        donors.append((d, h))
    acceptors = params[f"acceptors_{suffix}"]
    if any(type(i) is not int or i-1 not in members or elements[i-1] not in {"O", "N", "S"} for i in acceptors):
        raise ValidationError(f"位点 {suffix.upper()} 的受体需要填写组内的 O、N 或 S 原子编号。")
    if len(set(donors)) != len(donors) or len({h for _, h in donors}) != len(donors) or len(set(acceptors)) != len(acceptors):
        raise ValidationError("每侧的供体氢和受体编号必须唯一。")
    if not (donors or acceptors):
        raise ValidationError(f"位点 {suffix.upper()} 至少需要一个受体或显式供体键。")
    return members, np.asarray(donors, dtype=int).reshape(-1, 2), np.asarray(acceptors, dtype=int)-1


def _contacts(xyz, donors, acceptors, box, cutoff, angle_cutoff):
    from MDAnalysis.lib.distances import calc_angles, capped_distance

    if not len(donors) or not len(acceptors):
        return
    candidates, distances = capped_distance(xyz[donors[:, 0]], xyz[acceptors], max_cutoff=cutoff, box=box)
    if not len(candidates):
        return
    d, h = donors[candidates[:, 0]].T
    a = acceptors[candidates[:, 1]]
    angles = np.degrees(calc_angles(xyz[d], xyz[h], xyz[a], box=box))
    for i in np.flatnonzero((angles >= angle_cutoff) & (distances > 0)):
        yield int(d[i]), int(h[i]), int(a[i]), float(distances[i]), float(angles[i])


def _by_water(xyz, o, water_donors, site, box, cutoff, angle):
    _, site_donors, site_acceptors = site
    contacts = {}
    for donors, acceptors, water_is_donor in ((water_donors, site_acceptors, True), (site_donors, o, False)):
        for bond in _contacts(xyz, donors, acceptors, box, cutoff, angle):
            d, _, a, distance, dha = bond
            oxygen, partner = (d, a) if water_is_donor else (a, d)
            group = contacts.setdefault(oxygen, {})
            previous = group.get(partner)
            if previous is None or (dha, -distance) > (previous[4], -previous[3]):
                group[partner] = bond
    return contacts


def run_water_bridge(_method, inputs, params, folder, _gmx, command):
    from MDAnalysis.lib.distances import calc_bonds

    if not params["chemistry_reviewed"]:
        raise ValidationError("请确认显式氢、供体键、受体质子化和结构与轨迹原子顺序。")
    universe = structure_universe(inputs["structure"])
    atoms = universe.atoms
    elements = np.asarray([_normalized_element(e, name) for e, name in zip(
        getattr(atoms, "elements", [None]*len(atoms)), atoms.names,
    )])
    water = selected_group(universe, inputs["index"], params["water_oxygen_group"])
    if len(set(water.resindices)) != len(water) or any(elements[water.indices] != "O"):
        raise ValidationError("水组需要每个水残基仅有一个氧标记。")
    water_donors, water_atoms = [], set()
    for oxygen in water:
        members = oxygen.residue.atoms.indices
        hydrogen = members[elements[members] == "H"]
        if len(hydrogen) != 2 or sum(elements[members] == "O") != 1:
            raise ValidationError("每个所选水残基需要一个氧和两个显式氢，可含额外虚拟点。")
        water_donors.extend((oxygen.index, int(h)) for h in hydrogen)
        water_atoms.update(members)
    water_donors = np.asarray(water_donors, dtype=int)
    a, b = (_site(universe, inputs["index"], params, suffix, elements, water_atoms) for suffix in ("a", "b"))
    if a[0] & b[0]:
        raise ValidationError("水桥两端原子组不能重叠。")
    all_d, all_h = np.concatenate((water_donors, a[1], b[1])).T
    required = np.asarray(sorted(a[0] | b[0] | water_atoms))
    records, per_frame, pairs = (folder / name for name in ("water-bridges.csv", "bridge-frames.csv", "bridge-occupancy.csv"))
    count = bridge_frames = bridge_events = 0
    pair_counts = Counter()
    cutoff, angle = params["distance_cutoff_nm"], params["angle_cutoff_deg"]
    with records.open("w", newline="", encoding="ascii") as events, per_frame.open("w", newline="", encoding="ascii") as frames:
        event, frame = csv.writer(events), csv.writer(frames)
        header = ("donor", "hydrogen", "acceptor", "distance_nm", "dha_deg")
        event.writerow(("frame", "time_ps", "site_a_atom", "water_oxygen_atom", "site_b_atom",
                        *(f"{side}_{field}" for side in ("a", "b") for field in header)))
        frame.writerow(("frame", "time_ps", "bridging_waters", "site_atom_pairs", "bridge_events"))
        for selected, (number, time, xyz, matrix) in enumerate(selected_frames(inputs["trajectory"], len(atoms), params)):
            command.runner.raise_if_cancelled()
            if selected % params["frame_stride"]:
                continue
            box = periodic_box(matrix)
            if not np.isfinite(xyz[required]).all():
                raise ValidationError("水桥分析坐标存在非有限值。")
            bond_lengths = calc_bonds(xyz[all_d], xyz[all_h], box=box)
            if np.any((bond_lengths < .06) | (bond_lengths > .16)):
                raise ValidationError("指定供体-氢键长度超出 0.06–0.16 nm，请核对原子映射和键表。")
            left, right = (_by_water(xyz, water.indices, water_donors, site, box, cutoff, angle) for site in (a, b))
            waters = left.keys() & right.keys()
            seen = set()
            current = 0
            for o in sorted(waters):
                for i, first in sorted(left[o].items()):
                    for j, second in sorted(right[o].items()):
                        seen.add((i+1, j+1))
                        current += 1
                        values = tuple(value+1 if k < 3 else value for bond in (first, second) for k, value in enumerate(bond))
                        event.writerow((number, time, i+1, o+1, j+1, *values))
            frame.writerow((number, time, len(waters), len(seen), current))
            count += 1
            bridge_frames += bool(waters)
            bridge_events += current
            pair_counts.update(seen)
    if not count:
        raise ValidationError("给定时间范围没有可分析的帧。")
    with pairs.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("site_a_atom", "site_b_atom", "frames_with_bridge", "fraction_of_analyzed_frames"))
        writer.writerows((i, j, n, n/count) for (i, j), n in sorted(pair_counts.items()))
    return {"events": records, "frames": per_frame, "occupancy": pairs}, {
        "quantity": "single_water_hydrogen_bond_bridge", "frames": count, "frames_with_bridge": bridge_frames,
        "bridge_events": bridge_events, "bridged_atom_pairs": len(pair_counts), "water_markers": len(water),
    }
