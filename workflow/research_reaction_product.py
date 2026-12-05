"""Validate an imported full-system reaction endpoint for classical product MD."""

import csv
import json
import re
import shutil

import numpy as np

from analysis.periodic_assembly import _minimum_image
from analysis.provenance import hash_file_sha256

from .box_preview import gro_box_vectors
from .errors import ValidationError
from .research_methods import DataType
from .research_plumed import resolve_atom_selection
from .research_pulling import validate_dynamics_mdp, write_mdp
from .research_reaction_path import confirmed_entry
from .research_tasks import read_bundle


_GRO_FIELD = re.compile(r" *-?[0-9]+\.[0-9]{3}")


def _read_coordinates(path):
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    try:
        count = int(lines[1])
        atoms = lines[2:-1]
        if count <= 0 or len(atoms) != count:
            raise ValueError
        fields = [[line[i:i + 8] for i in (20, 28, 36)] for line in atoms]
        if any(len(z) != 8 or not all(_GRO_FIELD.fullmatch(v) for v in (x, y, z))
               for x, y, z in fields):
            raise ValueError
        positions = np.array(fields, dtype=float)
        box = np.asarray(gro_box_vectors(lines[-1].split()))
        if not np.isfinite(box).all() or float(np.linalg.det(box)) <= 1e-9:
            raise ValueError
    except (IndexError, ValueError) as exc:
        raise ValidationError(f"{path.name} 需要完整的单帧标准 8.3 GRO 坐标和有效周期盒。") from exc
    return atoms, positions, box, lines[-1]


def _product_order(path, count):
    if path is None:
        return list(range(count))
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = csv.DictReader(handle)
        if rows.fieldnames != ["reaction_atom", "product_atom"]:
            raise ValidationError("原子映射 CSV 表头须为 reaction_atom,product_atom。")
        order = {}
        try:
            for row in rows:
                if None in row:
                    raise ValueError
                reactant, product = int(row["reaction_atom"]), int(row["product_atom"])
                if not 1 <= reactant <= count or not 1 <= product <= count or product in order:
                    raise ValueError
                order[product] = reactant
        except (ValueError, TypeError, csv.Error) as exc:
            raise ValidationError("原子映射需要有效的、从 1 起算的唯一行号。") from exc
    if len(order) != count or len(set(order.values())) != count:
        raise ValidationError("原子映射必须覆盖全体系，并在反应与产物之间一一对应。")
    return [order[atom] - 1 for atom in range(1, count + 1)]


def _bond_distances(changes, initial, final, initial_box, final_box):
    if not changes:
        raise ValidationError("请至少定义一项成键或断键距离检查。")
    measured = []
    seen = set()
    for item in changes:
        if not isinstance(item, dict) or item.keys() != {"atoms", "change", "threshold_nm"}:
            raise ValidationError("每项检查需要 atoms、change 和 threshold_nm。")
        atoms = resolve_atom_selection(item["atoms"], {}, len(initial))
        change, threshold = item["change"], item["threshold_nm"]
        if (len(atoms) != 2 or change not in ("form", "break")
                or type(threshold) not in (int, float) or not 0 < threshold < float("inf")):
            raise ValidationError("距离检查需要两个不同原子、form 或 break，以及正的距离阈值（nm）。")
        pair = tuple(sorted(atoms))
        if pair in seen:
            raise ValidationError("同一原子对只能定义一项端点检查。")
        seen.add(pair)
        i, j = (i - 1 for i in pair)
        try:
            before = float(np.linalg.norm(_minimum_image(initial[i] - initial[j], initial_box)[0]))
            after = float(np.linalg.norm(_minimum_image(final[i] - final[j], final_box)[0]))
        except ValueError as exc:
            raise ValidationError("无法用周期盒可靠计算反应原子距离。") from exc
        crossed = before > threshold >= after if change == "form" else before < threshold <= after
        if not crossed:
            raise ValidationError(f"原子 {pair} 未按 {change} 跨越 {threshold:g} nm（{before:.4f} → {after:.4f} nm）。")
        measured.append({**item, "start_nm": before, "end_nm": after})
    return measured


def run_reaction_product(_method, inputs, params, folder, gmx, command):
    if not params["reaction_mapping_reviewed"]:
        raise ValidationError("请核对外部反应方法、产物身份、原子映射与周期边界。")
    source, bound = confirmed_entry(inputs["entry"])
    qmmm = inputs.get("qmmm")
    chemistry_source = "imported_reaction_endpoint"
    if qmmm is not None:
        reaction, assets = read_bundle(qmmm, DataType.REACTION_QMMM)
        metadata = reaction["metadata"]
        if (metadata.get("method") != "reaction_qmmm" or metadata.get("chemistry_status") != "driven_qmmm_completed"
                or not {"reaction_start", "structure", "reaction_log", "quantum_energy"} <= assets.keys()
                or metadata.get("entry_result_sha256") != source["entry_result_sha256"]
                or reaction["files"]["reaction_start"]["sha256"] != source["entry_structure_sha256"]):
            raise ValidationError("QM/MM 结果未完成，或与所选底物入袋帧不对应。")
        inputs = {**inputs, "reaction_start": assets["reaction_start"],
                  "reaction_end": assets["structure"], "reaction_log": assets["reaction_log"]}
        chemistry_source = "native_qmmm_endpoint"
    bound_atoms, bound_positions, bound_box, _ = _read_coordinates(bound)
    start_atoms, initial, initial_box, _ = _read_coordinates(inputs["reaction_start"])
    end_atoms, final, final_box, box_line = _read_coordinates(inputs["reaction_end"])
    template_atoms, _, _, _ = _read_coordinates(inputs["structure"])
    bound_labels = [atom[:15] for atom in bound_atoms]
    if any([atom[:15] for atom in endpoint] != bound_labels for endpoint in (start_atoms, end_atoms)):
        raise ValidationError("反应起点及终点必须保留入袋帧的原子标签和行顺序。")
    if not (np.allclose(initial, bound_positions, atol=.001, rtol=0)
            and np.allclose(initial_box, bound_box, atol=1e-5, rtol=0)):
        raise ValidationError("反应计算的实际起点须与入袋帧坐标、原始周期映像及盒子一致。")
    count = len(bound_atoms)
    if len(template_atoms) != count:
        raise ValidationError("产物模板必须保留反应体系的全部原子（包括副产物）。")
    order = _product_order(inputs.get("atom_map"), count)
    receptor = resolve_atom_selection(source["entry_fit_atoms"], {}, count)
    inverse = {reaction + 1: product for product, reaction in enumerate(order, 1)}
    fit = [inverse[index] for index in receptor]
    if any(template_atoms[product - 1][:15] != bound_atoms[original - 1][:15]
           for original, product in zip(receptor, fit, strict=True)):
        raise ValidationError("产物模板的受体对齐原子须与入袋受体保持相同名称和残基编号。")
    measured = _bond_distances(params["reaction_changes"], initial, final, initial_box, final_box)
    product_topology = hash_file_sha256(inputs["topology"])
    if source["substrate_topology_sha256"] == product_topology:
        raise ValidationError("反应产物需提供单独准备的产物态拓扑。")
    settings, _ = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    if settings.get("qmmm-cp2k-active", "no").casefold() not in {"no", "false"}:
        raise ValidationError("产物交接使用经典 MD 参数，请关闭 QM/MM。")

    structure = folder / "reaction-product.gro"
    records = [template[:20] + end_atoms[original][20:44]
               for template, original in zip(template_atoms, order, strict=True)]
    structure.write_text("\n".join(["Mapped reaction endpoint", str(count), *records, box_line]) + "\n", encoding="ascii")
    check_settings = folder / "product-check.mdp"
    tpr = folder / "product-check.tpr"
    processed = folder / "product-check.processed.mdp"
    write_mdp(check_settings, {**settings, "nsteps": 0})
    command([gmx, "grompp", "-f", str(check_settings), "-c", str(structure), "-r", str(structure),
             "-p", str(inputs["topology"]), "-n", str(inputs["index"]), "-o", str(tpr), "-po", str(processed)],
            required_inputs=[check_settings, structure, inputs["topology"], inputs["index"]], expected_outputs=[tpr, processed])
    files = {"structure": structure, "preflight_tpr": tpr, "preflight_mdp": processed}
    copied = {**{key: inputs[key] for key in ("topology", "index", "mdp", "reaction_log", "reaction_start", "reaction_end")},
              "bound_substrate": bound, "product_template": inputs["structure"]}
    if "atom_map" in inputs:
        copied["atom_map"] = inputs["atom_map"]
    for key, path in copied.items():
        files[key] = folder / (key.replace("_", "-") + path.suffix.casefold())
        shutil.copyfile(path, files[key])
    report = {**source, "product_fit_atoms": fit, "product_topology_sha256": product_topology,
              "bond_distances": measured, "chemistry_source": chemistry_source}
    if qmmm is not None:
        report["qmmm_result_sha256"] = hash_file_sha256(qmmm)
    files["report"] = folder / "reaction-handoff.json"
    files["report"].write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    command.emit(f"已核对 {len(measured)} 项端点距离并通过产物拓扑预检。")
    return files, report
