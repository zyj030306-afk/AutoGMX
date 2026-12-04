"""Water bridges from explicit donor bonds and a periodic hydrogen-bond graph."""

import csv
from collections import Counter, defaultdict, deque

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


def _water_network(xyz, oxygens, donors, left, right, box, cutoff, angle, order):
    from MDAnalysis.lib.distances import capped_distance

    if order == 1 or not left or not right:
        return {}
    reach = (order-1)*cutoff+1e-6
    if reach < .45*min(box[:3]):
        possible = []
        positions = xyz[oxygens]
        for end in (left, right):
            pairs = capped_distance(positions, xyz[list(end)], max_cutoff=reach, box=box, return_distances=False)
            possible.append(np.unique(pairs[:, 0]))
        oxygens = oxygens[np.intersect1d(*possible, assume_unique=True)]
        donors = donors[np.isin(donors[:, 0], oxygens)]
    network = defaultdict(dict)
    for bond in _contacts(xyz, donors, oxygens, box, cutoff, angle):
        d, _, a, distance, dha = bond
        prior = network[d].get(a)
        if prior is None or (dha, -distance) > (prior[4], -prior[3]):
            network[d][a] = network[a][d] = bond
    return network


def _water_paths(left, right, network, order):
    """Yield simple A-to-B oxygen paths, pruning branches too far from B."""
    distance = dict.fromkeys(right, 0)
    queue = deque(right)
    while queue:
        oxygen = queue.popleft()
        if distance[oxygen] == order-1:
            continue
        for neighbor in network.get(oxygen, ()):
            if neighbor not in distance:
                distance[neighbor] = distance[oxygen]+1
                queue.append(neighbor)

    def visit(chain, internal):
        oxygen = chain[-1]
        if oxygen in right:
            yield chain, internal
        remaining = order-len(chain)
        if not remaining:
            return
        for neighbor, bond in sorted(network.get(oxygen, {}).items()):
            if neighbor not in chain and distance.get(neighbor, order) < remaining:
                yield from visit((*chain, neighbor), (*internal, bond))

    for oxygen in sorted(left.keys() & distance.keys()):
        for chain, internal in visit((oxygen,), ()):
            for first, bond_a in sorted(left[oxygen].items()):
                for last, bond_b in sorted(right[chain[-1]].items()):
                    yield first, chain, last, (bond_a, *internal, bond_b)


def _bond_row(bond):
    d, h, a, distance, angle = bond
    return d+1, h+1, a+1, distance, angle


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
    chains, bonds, orders = (folder / name for name in ("bridge-chains.csv", "bridge-chain-bonds.csv", "bridge-order-occupancy.csv"))
    count = bridge_frames = bridge_events = 0
    pair_counts, order_counts, event_counts = Counter(), Counter(), Counter()
    cutoff, angle = params["distance_cutoff_nm"], params["angle_cutoff_deg"]
    order = params["max_water_order"]
    with (records.open("w", newline="", encoding="ascii") as events,
          per_frame.open("w", newline="", encoding="ascii") as frames,
          chains.open("w", newline="", encoding="ascii") as chain_file,
          bonds.open("w", newline="", encoding="ascii") as bond_file):
        event, frame = csv.writer(events), csv.writer(frames)
        chain_writer, bond_writer = csv.writer(chain_file), csv.writer(bond_file)
        header = ("donor", "hydrogen", "acceptor", "distance_nm", "dha_deg")
        event.writerow(("frame", "time_ps", "site_a_atom", "water_oxygen_atom", "site_b_atom",
                        *(f"{side}_{field}" for side in ("a", "b") for field in header)))
        frame.writerow(("frame", "time_ps", "bridging_waters", "site_atom_pairs", "bridge_events"))
        chain_writer.writerow(("frame", "time_ps", "bridge_in_frame", "water_order", "site_a_atom",
                               "water_oxygen_atoms_a_to_b", "site_b_atom"))
        bond_writer.writerow(("frame", "bridge_in_frame", "edge_a_to_b", *header))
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
            network = _water_network(xyz, water.indices, water_donors, left, right, box, cutoff, angle, order)
            waters, seen, seen_orders = set(), set(), set()
            current = 0
            for current, (i, chain, j, edge_bonds) in enumerate(_water_paths(left, right, network, order), 1):
                if current > 100000:
                    raise ValidationError(f"第 {number} 帧的水桥链超过 100000 条。请缩小位点或水组，或调低水桥阶数。")
                if current % 256 == 0:
                    command.runner.raise_if_cancelled()
                size = len(chain)
                seen.add((i+1, j+1))
                seen_orders.add((i+1, j+1, size))
                waters.update(chain)
                event_counts[size] += 1
                chain_writer.writerow((number, time, current, size, i+1, " ".join(str(o+1) for o in chain), j+1))
                bond_writer.writerows((number, current, k, *_bond_row(bond)) for k, bond in enumerate(edge_bonds, 1))
                if size == 1:
                    event.writerow((number, time, i+1, chain[0]+1, j+1, *_bond_row(edge_bonds[0]), *_bond_row(edge_bonds[1])))
            frame.writerow((number, time, len(waters), len(seen), current))
            count += 1
            bridge_frames += bool(waters)
            bridge_events += current
            pair_counts.update(seen)
            order_counts.update(seen_orders)
    if not count:
        raise ValidationError("给定时间范围没有可分析的帧。")
    with pairs.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("site_a_atom", "site_b_atom", "frames_with_bridge", "fraction_of_analyzed_frames"))
        writer.writerows((i, j, n, n/count) for (i, j), n in sorted(pair_counts.items()))
    with orders.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("site_a_atom", "site_b_atom", "water_order", "frames_with_bridge", "fraction_of_analyzed_frames"))
        writer.writerows((i, j, n_waters, n, n/count) for (i, j, n_waters), n in sorted(order_counts.items()))
    return {"events": records, "frames": per_frame, "occupancy": pairs, "chains": chains,
            "chain_bonds": bonds, "order_occupancy": orders}, {
        "quantity": "single_water_hydrogen_bond_bridge" if order == 1 else "multi_order_water_hydrogen_bond_bridge",
        "frames": count, "frames_with_bridge": bridge_frames, "bridge_events": bridge_events,
        "max_water_order": order, "events_by_order": dict(sorted(event_counts.items())),
        "bridged_atom_pairs": len(pair_counts), "water_markers": len(water),
    }
