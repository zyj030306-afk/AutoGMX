"""PLUMED path contracts and opt-in integration with a real GROMACS kernel."""

import math
import os
from pathlib import Path

import pytest

from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_path_metad import build_path_metadynamics, read_path_frames
from workflow.research_tasks import compile_plan, read_bundle, run_plan


def _make_structure(base):
    coordinates = [(1.0, 1.0, 1.0), (1.4, 1.0, 1.0), (1.0, 1.4, 1.0), (1.0, 1.0, 1.4)]
    for name, shift in (("start", 0), ("target", 0.06)):
        with (base/f"{name}.gro").open("w", encoding="ascii") as handle:
            handle.write(f"{name} tetrahedron\n4\n")
            for i, (x,y,z) in enumerate(coordinates, 1):
                handle.write(f"{1:5d}{'TET':<5}{f'A{i}':>5}{i:5d}{x+(shift if i==4 else 0):8.3f}{y:8.3f}{z:8.3f}\n")
            handle.write("   4.00000   4.00000   4.00000\n")
    topology = """[ defaults ]
1 2 no 1.0 1.0
[ atomtypes ]
X 20.0 0.0 A 0.3 0.0
[ moleculetype ]
TET 1
[ atoms ]
"""
    topology += "".join(f"{i} X 1 TET A{i} {i} 0 20\n" for i in range(1,5))
    topology += "[ bonds ]\n"
    for i in range(4):
        for j in range(i):
            topology += f"{i+1} {j+1} 1 {math.dist(coordinates[i],coordinates[j]):.8f} 150\n"
    topology += "[ system ]\nTetrahedron\n[ molecules ]\nTET 1\n"
    (base/"system.top").write_text(topology, encoding="ascii")
    (base/"index.ndx").write_text("[ System ]\n1 2 3 4\n[ Fit ]\n1 2 3\n[ Measure ]\n1 2 3 4\n", encoding="ascii")
    example = Path(__file__).resolve().parents[1] / "examples" / "research" / "base.mdp"
    (base/"system.mdp").write_bytes(example.read_bytes())
    return {"structure": str(base/"start.gro"), "topology": str(base/"system.top"),
            "mdp": str(base/"system.mdp"), "index": str(base/"index.ndx")}


def _write_reference(path):
    with path.open("w", encoding="ascii") as handle:
        for shift in (0.0, 0.8, 1.6):
            points = [(10,10,10),(14,10,10),(10,14,10),(10+shift,10,14)]
            for i,(x,y,z) in enumerate(points,1):
                handle.write(f"ATOM  {i:5d}  C   UNK A   1    {x:8.3f}{y:8.3f}{z:8.3f}{float(i<4):6.2f}{1:6.2f}\n")
            handle.write("END\n")


def test_path_metad_builder_binds_mapping_and_plumed_physical_units(tmp_path):
    inputs = {key:Path(val) for key,val in _make_structure(tmp_path).items()}
    references = tmp_path/"three.pdb"
    inputs["references"] = references
    _write_reference(references)
    params = {"frames_reviewed":True, "bias_path_deviation":True, "sigma_s":0.1, "sigma_z_nm2":0.005,
              "steps":100, "pace":10, "temperature_K":300, "bias_factor":8, "height_kj_mol":1,
              "smoothing_nm_minus2":100, "colvar_stride":5}
    text, local, info = build_path_metadynamics(inputs, params, tmp_path)
    assert "PATHMSD REFERENCE=path-reference.pdb LAMBDA=100 NOPBC" in text
    assert "METAD ARG=path.sss,path.zzz SIGMA=0.1,0.005 HEIGHT=1 PACE=10" in text
    assert info["cv_units"] == ["dimensionless","nm²"]
    assert len(read_path_frames(local,4)[0]) == 3
    lines = references.read_text().splitlines()
    lines[8] = lines[8][:54] + "  1.00" + lines[8][60:]
    references.write_text("\n".join(lines)+"\n")
    with pytest.raises(ValidationError, match="权重"):
        build_path_metadynamics(inputs, params, tmp_path)


@pytest.mark.integration
def test_native_plumed_metad_tmd_path_and_fes(tmp_path):
    gmx = os.environ.get("AUTOGMX_TEST_PLUMED_GMX")
    kernel = os.environ.get("AUTOGMX_TEST_PLUMED_KERNEL")
    plumed = os.environ.get("AUTOGMX_TEST_PLUMED_EXE")
    if not all((gmx,kernel,plumed)):
        pytest.skip("Requires local GROMACS with a loadable PLUMED kernel and CLI")
    inputs = {**_make_structure(tmp_path), "plumed_kernel":kernel}
    domain = {"steps":160,"stride":10,"colvar_stride":10}
    metad = {**domain,"height_kj_mol":0.25,"pace":20,
             "cvs":[{"kind":"distance","atoms":[1,4],"sigma":0.03}]}
    path = {**domain,"height_kj_mol":0.25,"pace":20,"temperature_K":300,"bias_factor":8,
            "smoothing_nm_minus2":100,"sigma_s":0.1,"frames_reviewed":True}
    tasks = [
        {"id":"meta","method":"metad","inputs":inputs,"parameters":metad},
        {"id":"wt","method":"wt_metad","inputs":inputs,"parameters":{**metad,"temperature_K":300,"bias_factor":8}},
        {"id":"target","method":"tmd","inputs":{**inputs,"target": str(tmp_path/"target.gro")},
         "parameters":{**domain, "initial_rmsd_nm":0.05, "force_constant":300, "align_group":"Fit",
                       "measure_group":"Measure","target_mapping_reviewed":True}},
        {"id":"nodes","method":"tmd_path","inputs":{"sampling":{"task":"target"}},
         "parameters":{"milestones":4,"frames_reviewed":True}},
        {"id":"path","method":"path_metad","inputs":{**inputs,"path":{"task":"nodes"}},"parameters":path},
        {"id":"fes","method":"metad_fes","inputs":{"sampling":{"task":"path"},"plumed":plumed},
         "parameters":{"bins":20}},
    ]
    plan=compile_plan({"schema_version":1,"tasks":tasks},tmp_path)
    out=run_plan(plan,[task["id"] for task in tasks],tmp_path/"real-plumed",gmx=gmx,emit=lambda _:None)
    for key in ("meta","wt","path"):
        info, files=read_bundle(out[key],DataType.BIASED)
        assert info["metadata"]["deposited_hills"] > 2
        assert files["colvar"].is_file()
    path_data, _=read_bundle(out["nodes"],DataType.PATH_REFERENCE)
    assert len(path_data["metadata"]["times_ps"])==4
    data, _=read_bundle(out["fes"],DataType.FES)
    assert data["metadata"]["grid_rows"]>10
