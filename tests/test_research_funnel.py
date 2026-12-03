"""Analytical radial correction and opt-in native PLUMED funnel geometry."""

import math
import os
from pathlib import Path

import numpy as np
import pytest
from scipy.integrate import quad

from analysis.research_funnel import effective_radial_area
from analysis.research_reweighting import R
from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_plumed_repeats import native_columns
from workflow.research_tasks import compile_plan, read_bundle, run_plan, write_bundle


def test_soft_funnel_area_matches_quadrature_and_standard_state(tmp_path):
    radius, kappa, temp = .12, 900, 300
    rt = R * temp
    radial_integrand = lambda r: 2 * math.pi * r * math.exp(-kappa * max(r - radius, 0)**2 / rt)
    area = effective_radial_area(radius, kappa, rt)
    assert area == pytest.approx(quad(radial_integrand, 0, radius)[0] + quad(radial_integrand, radius, np.inf)[0])
    grid = tmp_path / "flat.dat"
    grid.write_text("#! FIELDS axial file.free der_axial\n" +
                    "".join(f"{x:.3f} 10 0\n" for x in np.linspace(0, 3, 121)))
    source = write_bundle(tmp_path / "pmf.json", DataType.FES, {"fes": grid},
                          {"source_method": "funnel_metad", "ensemble": "funnel_restrained", "temperature_K": temp,
                           "restraint": "analytic_radial_kappa_times_squared_excess", "radius_nm": radius,
                           "radial_kappa": kappa, "bound_region_nm": [.1, .9], "bulk_region_nm": [2, 2.8],
                           "bound_frames": 50, "bulk_frames": 100, "between_region_transitions": 10})
    task = {"id": "binding", "method": "funnel_binding", "inputs": {"pmf": str(source)},
            "parameters": {"assumptions_reviewed": True, "concentration_M": 1}}
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    result = run_plan(plan, ["binding"], tmp_path / "analysis", gmx="", emit=lambda _: None)
    data, _ = read_bundle(result["binding"], DataType.FUNNEL_BINDING)
    expected = -rt * math.log(.602214076 * area * .8)
    assert data["metadata"]["standard_binding_kj_mol"] == pytest.approx(expected)
    task["parameters"]["min_transitions"] = 11
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    with pytest.raises(ValidationError, match="采样不足"):
        run_plan(plan, ["binding"], tmp_path / "rejected", gmx="", emit=lambda _: None)


@pytest.mark.integration
def test_native_analytic_funnel_geometry_restraint_and_pmf(tmp_path):
    from test_research_plumed_paths import _make_structure

    gmx = os.environ.get("AUTOGMX_TEST_PLUMED_GMX")
    kernel = os.environ.get("AUTOGMX_TEST_PLUMED_KERNEL")
    plumed = os.environ.get("AUTOGMX_TEST_PLUMED_EXE")
    if not all((gmx, kernel, plumed)):
        pytest.skip("Requires GROMACS with PLUMED kernel and CLI")
    inputs = {**_make_structure(tmp_path), "plumed_kernel": kernel}
    index = Path(inputs["index"])
    index.write_text(index.read_text() + "[ Ligand ]\n4\n")
    params = {"steps": 160, "stride": 20, "colvar_stride": 10, "pace": 20,
              "height_kj_mol": .05, "sigma_nm": .04, "bias_factor": 8, "temperature_K": 300,
              "align_group": "Fit", "ligand_group": "Ligand", "anchor_atom": 1, "geometry_reviewed": True,
              "axis_start_nm": [1, 1.15, 1], "axis_end_nm": [1, 1.15, 2], "z_min_nm": .05, "z_max_nm": .9,
              "switch_nm": .3, "radius_nm": .1, "cone_angle_deg": 30, "radial_kappa": 1000, "axial_kappa": 1000}
    tasks = [{"id": "funnel", "method": "funnel_metad", "inputs": inputs, "parameters": params},
             {"id": "pmf", "method": "funnel_pmf", "inputs": {"sampling": {"task": "funnel"}, "plumed": plumed},
              "parameters": {"bound_region_nm": [.1, .28], "bulk_region_nm": [.35, .6], "bins": 30}}]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    root = tmp_path / "workflow"
    result = run_plan(plan, ["funnel"], root, gmx=gmx, emit=lambda _: None)
    data, artifacts = read_bundle(result["funnel"], DataType.FUNNEL_RUN)
    assert data["metadata"]["deposited_hills"] >= 2
    z, radius, bias = next(native_columns(artifacts["colvar"], ("axial", "radial", "cone.bias")))
    assert (z, radius, bias) == pytest.approx((.4, .15, 2.5), abs=1e-6)
    result = run_plan(plan, ["pmf"], root, gmx="", emit=lambda _: None)
    data, _ = read_bundle(result["pmf"], DataType.FES)
    assert data["metadata"]["ensemble"] == "funnel_restrained"
    assert data["metadata"]["grid_rows"] >= 30
    assert data["metadata"]["bulk_frames"] > 0
