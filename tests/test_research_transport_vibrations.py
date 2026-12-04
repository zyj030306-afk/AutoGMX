"""Analytical checks and native GROMACS fixtures for transport and modes."""

import csv
import os
from pathlib import Path
import struct
import subprocess

import numpy as np
import pytest

from analysis.research_vibrations import quasi_harmonic_spectrum
from test_research_plumed_paths import _make_structure
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan, write_bundle


def _rows(path):
    with path.open(newline="", encoding="ascii") as handle:
        return list(csv.DictReader(handle))


def _native(gmx, folder, *args):
    subprocess.run([gmx, *map(str, args)], cwd=folder, check=True, capture_output=True, timeout=60)


def _write_xtc(path, frames):
    with path.open("wb") as handle:
        for step, coordinates in enumerate(frames):
            handle.write(struct.pack(">iiif9fi12f", 1995, 4, step, step, *list((4*np.eye(3)).flat), 4, *list(coordinates.flat)))


def test_diffusion_uses_msd_dimensions_without_gromacs(tmp_path):
    xvg = tmp_path / "msd.xvg"
    xvg.write_text("".join(f"{time} {time*.08}\n" for time in range(11)), encoding="ascii")
    source = write_bundle(tmp_path / "source.json", DataType.MSD, {"msd_native": xvg}, {"direction": "xy"})
    task = {"id": "d", "method": "diffusion", "inputs": {"msd": str(source)}, "parameters": {
        "fit_begin_ps": 2, "fit_end_ps": 8, "diffusive_regime_reviewed": True}}
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    done = run_plan(plan, ["d"], tmp_path / "output", gmx="", emit=lambda _: None)
    info, files = read_bundle(done["d"], DataType.DIFFUSION)
    assert info["metadata"]["diffusion_nm2_per_ps"] == pytest.approx(.02)
    assert info["metadata"]["diffusion_m2_per_s"] == pytest.approx(2e-8)
    assert info["metadata"]["r_squared"] == pytest.approx(1)
    assert len(_rows(files["fit"])) == 7


def test_quasi_harmonic_frequency_and_entropy_follow_oscillator_formula():
    waves, entropy = quasi_harmonic_spectrum([.01, .04], 300)
    assert waves == pytest.approx([83.845, 41.9225], rel=.0001)
    assert 0 < entropy[0] < entropy[1]


@pytest.mark.integration
def test_native_rdf_msd_and_qha(tmp_path):
    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires native GROMACS")
    inputs = _make_structure(tmp_path)
    ndx = Path(inputs["index"])
    with ndx.open("a", encoding="ascii") as handle:
        handle.write("[ First atom ]\n1\n[ Fourth atom ]\n4\n")
    tpr = tmp_path / "topol.tpr"
    _native(gmx, tmp_path, "grompp", "-f", inputs["mdp"], "-p", inputs["topology"], "-c", inputs["structure"], "-o", tpr)
    reference = np.array([[1, 1, 1], [1.4, 1, 1], [1, 1.4, 1], [1, 1, 1.4]])
    moving, fluctuating = (tmp_path / f"{name}.xtc" for name in ("moving", "fluctuating"))
    _write_xtc(moving, ((reference + [2.8+.04*frame, 0, 0]) % 4 for frame in range(20)))
    random = np.random.default_rng(921)
    frames = [reference + random.normal(0, .02, reference.shape) for _ in range(48)]
    _write_xtc(fluctuating, frames)
    shared = {"tpr": str(tpr), "index": str(ndx), "trajectory": str(moving)}
    tasks = [
        {"id": "rdf", "method": "rdf", "inputs": shared,
         "parameters": {"reference_group": "First atom", "target_group": "Fourth atom", "max_radius_nm": .8}},
        {"id": "msd", "method": "msd", "inputs": shared, "parameters": {
            "atom_group": "System", "direction": "x", "origin_interval_ps": 2, "max_lag_ps": 8,
            "continuous_trajectory_reviewed": True}},
        {"id": "qha", "method": "qha", "inputs": {**shared, "trajectory": str(fluctuating)},
         "parameters": {"atom_group": "System", "temperature_K": 300, "ensemble_reviewed": True}},
    ]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    done = run_plan(plan, ["rdf", "msd", "qha"], tmp_path / "results", gmx=gmx, emit=lambda _: None)
    _, rdf = read_bundle(done["rdf"], DataType.RDF)
    peak = max(_rows(rdf["rdf"]), key=lambda row: float(row["g_r"]))
    assert float(peak["distance_nm"]) == pytest.approx(.4, abs=.011)
    assert float(_rows(rdf["coordination"])[-1]["mean_atoms_within_radius"]) == 1
    _, msd = read_bundle(done["msd"], DataType.MSD)
    for row in _rows(msd["msd"]):
        assert float(row["msd_nm2"]) == pytest.approx((.04*float(row["lag_ps"]))**2, abs=3e-7)
    qha, paths = read_bundle(done["qha"], DataType.QHA)
    assert qha["metadata"]["retained_modes"] == 6
    assert qha["metadata"]["full_internal_rank"]
    assert qha["metadata"]["retained_mode_entropy_j_mol_k"] > 0
    centered_reference = reference - reference.mean(axis=0)
    aligned = []
    for frame in frames:
        centered = frame - frame.mean(axis=0)
        u, _, v = np.linalg.svd(centered.T @ centered_reference)
        assert np.linalg.det(u @ v) > 0
        aligned.append((centered @ u @ v).ravel())
    spectrum = np.linalg.eigvalsh(20*np.cov(aligned, rowvar=False, bias=True))[::-1][:6]
    actual = [float(row["variance_u_nm2"]) for row in _rows(paths["modes"])]
    assert actual == pytest.approx(spectrum, rel=.0001)


@pytest.mark.integration
def test_native_nma_uses_structure_and_full_precision_minimum(tmp_path):
    gmx = os.environ.get("AUTOGMX_TEST_DOUBLE_GMX")
    if not gmx:
        pytest.skip("Requires double-precision GROMACS")
    paths = _make_structure(tmp_path)
    task = {"id": "nma", "method": "nma", "inputs": {
        "structure": str(tmp_path / "target.gro"), "topology": paths["topology"]},
        "parameters": {"structure_reviewed": True, "temperature_K": 300, "animation_frames": 24}}
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    done = run_plan(plan, ["nma"], tmp_path / "results", gmx=gmx, emit=lambda _: None)
    bundle, files = read_bundle(done["nma"], DataType.NORMAL_MODES)
    values = [float(row["eigenvalue_ps_inverse_squared"]) for row in _rows(files["modes"])]
    assert values == pytest.approx([7.5, 7.5, 7.5, 18.75, 18.75, 30], abs=.001)
    assert bundle["metadata"]["maximum_force_kj_mol_nm"] < .001
    models = files["animation"].read_text().split("ENDMDL")[:-1]
    assert len(models) == 24
    assert [row[30:54] for row in models[0].splitlines() if row.startswith("ATOM")] != [
        row[30:54] for row in models[6].splitlines() if row.startswith("ATOM")]
