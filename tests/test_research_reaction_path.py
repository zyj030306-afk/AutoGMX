"""Real backend checks for docking-guided entry and prepared-product release."""

import os
from pathlib import Path

import pytest

from test_research_plumed_paths import _make_structure
from workflow.errors import ValidationError
from workflow.research_catalog import scan_conformations, verify_sampling_entry
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan


@pytest.mark.integration
def test_native_docking_substrate_and_product_release(tmp_path):
    gmx = os.environ.get("AUTOGMX_TEST_PLUMED_GMX")
    kernel = os.environ.get("AUTOGMX_TEST_PLUMED_KERNEL")
    if not gmx or not kernel:
        pytest.skip("Requires native GROMACS with PLUMED")
    inputs = _make_structure(tmp_path)
    original = Path(inputs["structure"])
    lines = original.read_text().splitlines()
    lines[5] = lines[5][:36] + f"{1.75:8.3f}"
    original.write_text("\n".join(lines) + "\n")
    (tmp_path / "poses.pdbqt").write_text("MODEL        1\nREMARK VINA RESULT: -5.0 0.0 0.0\n"
        f"ATOM  {17:5d}  C1  LIG A   1    {10:8.3f}{10:8.3f}{14:8.3f}  0.00  0.00    0.000 C\nENDMDL\n")
    (tmp_path / "map.csv").write_text("pose_atom,system_atom\n17,4\n")
    ndx = Path(inputs["index"])
    ndx.write_text(ndx.read_text() + "[ Substrate ]\n4\n")
    product = tmp_path / "product.gro"
    product_lines = Path(tmp_path / "target.gro").read_text().splitlines()
    product_lines[5] = product_lines[5][:10] + f"{'P4':>5s}" + product_lines[5][15:]
    product.write_text("\n".join(product_lines) + "\n")
    product_top = tmp_path / "product.top"
    product_top.write_text(Path(inputs["topology"]).read_text().replace("A4", "P4"))
    product_ndx = tmp_path / "product.ndx"
    product_ndx.write_text(ndx.read_text().replace("Substrate", "Product"))
    tasks = [
        {"id": "dock", "method": "vina_conformation", "inputs": {
            "poses": "poses.pdbqt", "structure": inputs["structure"], "index": inputs["index"], "atom_map": "map.csv",
        }, "parameters": {"ligand_group": "Substrate", "mapping_reviewed": True}},
        {"id": "entry", "method": "substrate_entry", "inputs": {**inputs, "plumed_kernel": kernel,
            "target": {"task": "dock"}}, "parameters": {
            "steps": 600, "stride": 10, "entry_rmsd_nm": .1, "align_group": "Fit", "measure_group": "Substrate",
            "force_constant": 3000, "target_mapping_reviewed": True}},
        {"id": "release", "method": "product_release", "inputs": {
            "entry": {"task": "entry"}, "structure": "product.gro", "topology": "product.top",
            "index": "product.ndx", "mdp": inputs["mdp"],
        }, "parameters": {
            "steps": 600, "stride": 10, "reference_group": "Fit", "mobile_group": "Product",
            "product_receptor_fit_group": "Fit", "receptor_rmsd_limit_nm": .25, "force_constant": 3000,
            "rate_nm_ps": .2, "release_distance_nm": .55, "product_state_reviewed": True}},
    ]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    root = tmp_path / "workflow"
    results = run_plan(plan, ["dock", "entry", "release"], root, gmx=gmx, emit=lambda _: None)
    entry, frames = read_bundle(results["entry"], DataType.SUBSTRATE_ENTRY)
    assert entry["metadata"]["entry_confirmed"]
    assert 0 < entry["metadata"]["entry_time_ps"]
    assert entry["metadata"]["initial_substrate_rmsd_nm"] == pytest.approx(.35, abs=.002)
    bound = next(row for row in scan_conformations([root], (".gro",)) if row.source_role == "bound_substrate")
    verify_sampling_entry(bound, (".gro",))
    assert Path(bound.binding) == frames["bound_substrate"]
    assert bound.frame == entry["metadata"]["entry_frame"]
    released, files = read_bundle(results["release"], DataType.SMD)
    assert released["metadata"]["chemistry_source"] == "user_prepared_product_state"
    assert released["metadata"]["release_distance_criterion_met"]
    assert released["metadata"]["final_pocket_distance_nm"] > released["metadata"]["initial_pocket_distance_nm"]
    assert released["metadata"]["entry_frame"] == entry["metadata"]["entry_frame"]
    assert released["metadata"]["substrate_topology_sha256"] != released["metadata"]["product_topology_sha256"]
    assert "P4" in files["structure"].read_text()
    assert files["product_release_report"].is_file()
    tasks[-1]["inputs"]["topology"] = inputs["topology"]
    invalid = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    with pytest.raises(ValidationError, match="产物态拓扑"):
        run_plan(invalid, ["release"], root, gmx=gmx, emit=lambda _: None)

    # The fake endpoint and log exercise the interface, not a chemical mechanism.
    start = frames["bound_substrate"]
    endpoint = tmp_path / "endpoint.gro"
    endpoint.write_bytes(start.read_bytes())
    (tmp_path / "external.log").write_text("Synthetic endpoint compatibility test\n")
    imported = {"id": "reaction", "method": "reaction_product", "inputs": {
        "entry": {"task": "entry"}, "reaction_start": str(start), "reaction_end": "endpoint.gro",
        "reaction_log": "external.log", "structure": "product.gro", "topology": "product.top",
        "index": "product.ndx", "mdp": inputs["mdp"],
    }, "parameters": {"reaction_mapping_reviewed": True, "reaction_changes": [
        {"atoms": [1, 4], "change": "form", "threshold_nm": .25},
    ]}}
    release = {**tasks[-1], "inputs": {"reaction": {"task": "reaction"}},
               "parameters": {**tasks[-1]["parameters"], "steps": 900, "release_distance_nm": .45}}
    linked = compile_plan({"schema_version": 1, "tasks": [*tasks[:2], imported, release]}, tmp_path)
    with pytest.raises(ValidationError, match="未按 form 跨越"):
        run_plan(linked, ["reaction"], root, gmx=gmx, emit=lambda _: None)
    lines = start.read_text().splitlines()
    lines[5] = lines[5][:20] + lines[2][20:36] + f"{float(lines[2][36:44]) + .2:8.3f}"
    endpoint.write_text("\n".join(lines) + "\n")
    results = run_plan(linked, ["reaction", "release"], root, gmx=gmx, emit=lambda _: None)
    reaction, assets = read_bundle(results["reaction"], DataType.REACTION_PRODUCT)
    assert reaction["metadata"]["entry_frame"] == entry["metadata"]["entry_frame"]
    assert reaction["metadata"]["bond_distances"][0]["end_nm"] == pytest.approx(.2)
    assert assets["preflight_tpr"].is_file()
    assert assets["structure"].read_text().splitlines()[5][20:44] == lines[5][20:44]
    result, outputs = read_bundle(results["release"], DataType.SMD)
    assert result["metadata"]["chemistry_source"] == "imported_reaction_endpoint"
    assert result["metadata"]["product_initial_structure_sha256"] == reaction["files"]["structure"]["sha256"]
    assert result["metadata"]["release_distance_criterion_met"]
    assert "P4" in outputs["structure"].read_text()
    row = next(row for row in scan_conformations([root], (".gro",)) if row.source_manifest == results["reaction"])
    verify_sampling_entry(row, (".gro",))


def test_product_release_rejects_a_missed_entry_before_pulling(tmp_path):
    from workflow.research_reaction_path import run_product_release
    from workflow.research_tasks import write_bundle

    structure = Path(_make_structure(tmp_path)["structure"])
    manifest = write_bundle(tmp_path / "unreached.json", DataType.SUBSTRATE_ENTRY, {"structure": structure},
                            {"method": "substrate_entry", "entry_confirmed": False})
    with pytest.raises(ValidationError, match="达到对接姿势阈值"):
        run_product_release("product_release", {"entry": manifest}, {}, tmp_path, None, None)


def test_reaction_product_geometry_and_mapping_validation(tmp_path):
    import numpy as np

    from workflow.research_reaction_product import _bond_distances, _product_order

    atom_map = tmp_path / "map.csv"
    atom_map.write_text("reaction_atom,product_atom\n1,2\n2,1\n")
    assert _product_order(atom_map, 2) == [1, 0]
    atom_map.write_text("reaction_atom,product_atom\n1,2\n1,1\n")
    with pytest.raises(ValidationError, match="一一对应"):
        _product_order(atom_map, 2)
    box = 4 * np.eye(3)
    initial = np.asarray([[0.1, 0, 0], [3.9, 0, 0]])
    final = np.asarray([[0.1, 0, 0], [3.4, 0, 0]])
    changes = [{"atoms": [1, 2], "change": "break", "threshold_nm": .4}]
    report = _bond_distances(changes, initial, final, box, box)
    assert report[0]["start_nm"] == pytest.approx(.2)
    assert report[0]["end_nm"] == pytest.approx(.7)
    with pytest.raises(ValidationError, match="未按 break 跨越"):
        _bond_distances(changes, final, initial, box, box)


def test_qmmm_preparation_and_native_preflight(tmp_path):
    from analysis.provenance import hash_file_sha256
    from workflow.errors import DependencyError
    from workflow.research_pulling import read_mdp, write_mdp
    from workflow.research_tasks import write_bundle
    from workflow.runner import CommandRunner

    inputs = _make_structure(tmp_path)
    start, topology, mdp = (Path(inputs[k]) for k in ("structure", "topology", "mdp"))
    topology.write_text(topology.read_text().replace("A1 1 0 20", "A1 1 0.1 20").replace("A2 2 0 20", "A2 2 -0.1 20"))
    entry = write_bundle(tmp_path / "entry.json", DataType.SUBSTRATE_ENTRY, {"bound_substrate": start}, {
        "method": "substrate_entry", "entry_confirmed": True, "entry_frame": 5, "entry_time_ps": 1.0,
        "entry_fit_atoms": [1, 2, 3], "topology_sha256": hash_file_sha256(topology),
    })
    write_mdp(mdp, {**read_mdp(mdp), "integrator": "md", "dt": .001, "constraints": "none",
                    "tcoupl": "no", "coulombtype": "PME"})
    prep = {"id": "prepare", "method": "reaction_qmmm_input", "inputs": {
        "entry": str(entry), **{k: inputs[k] for k in ("topology", "mdp", "index")},
    }, "parameters": {"qm_region_reviewed": True, "qm_group": "Measure", "qm_charge": 0,
                      "qm_multiplicity": 1, "steps": 40, "stride": 10, "reaction_restraints": [
                          {"atoms": [1, 4], "target_nm": .25, "force_constant": 1000},
                          {"atoms": [2, 4], "target_nm": .65, "force_constant": 800},
                      ]}}
    run = {"id": "calculate", "method": "reaction_qmmm", "inputs": {"prepared": {"task": "prepare"}}}
    plan = compile_plan({"schema_version": 1, "tasks": [prep, run]}, tmp_path)
    root = tmp_path / "workflow"
    results = run_plan(plan, ["prepare"], root, gmx="", emit=lambda _: None)
    prepared, assets = read_bundle(results["prepare"], DataType.REACTION_QMMM_INPUT)
    props = read_mdp(assets["mdp"])
    assert prepared["metadata"]["chemistry_status"] == "prepared"
    assert assets["structure"].read_bytes() == start.read_bytes()
    assert props["qmmm-cp2k-active"] == "yes"
    assert props["qmmm-cp2k-qmgroup"] == "Measure"
    assert float(props["pull-coord1-rate"]) == pytest.approx(-3.75)
    assert float(props["pull-coord2-rate"]) > 0
    assert props["pull-ngroups"] == "3"
    assert props["pull-coord1-groups"] == "1 3" and props["pull-coord2-groups"] == "2 3"

    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if gmx:
        runner = CommandRunner(tmp_path / "logs", resume=False)
        # Validate the distance schedule with the real preprocessor even when
        # the test GROMACS was built without CP2K.
        classical = tmp_path / "classical-check.mdp"
        write_mdp(classical, {k: v for k, v in props.items() if not k.startswith("qmmm-cp2k-")})
        tpr = tmp_path / "check.tpr"
        runner.run([gmx, "grompp", "-f", classical, "-c", assets["structure"], "-p", assets["topology"],
                    "-n", assets["index"], "-o", tpr], cwd=tmp_path, expected_outputs=[tpr])
        version = runner.run([gmx, "--version"], cwd=tmp_path)
        if "disabled" in next((line for line in version.stdout.splitlines() if "CP2K support:" in line), ""):
            with pytest.raises(DependencyError, match="未链接 CP2K"):
                run_plan(plan, ["calculate"], root, gmx=gmx, emit=lambda _: None)
