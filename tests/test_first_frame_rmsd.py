import numpy as np
import pytest
from analysis.first_frame_rmsd import mass_weighted_rmsd
from workflow.errors import ValidationError


def coordinates():
    return np.array([[0, 0, 0], [2, 0, 0], [0, 2, 0], [1, 1, 3]], dtype=float)


def test_same_frame_naturally_zero():
    xyz = coordinates()
    value = mass_weighted_rmsd(xyz, xyz, [12, 14, 16, 32], [0, 1, 2], [3])
    assert value < 1e-12


def test_protein_aligned_ligand_translation_is_not_removed():
    ref = coordinates()
    mobile = ref.copy()
    mobile[3] += [3, 0, 0]
    assert mass_weighted_rmsd(mobile, ref, [12, 14, 16, 32], [0, 1, 2], [3]) == pytest.approx(3)


def test_rigid_system_motion_is_removed():
    ref = coordinates()
    rotation = np.array([[0,-1,0], [1,0,0], [0,0,1]])
    mobile = ref @ rotation + [10, 20, 30]
    assert mass_weighted_rmsd(mobile, ref, [12,14,16,32], [0,1,2], [3]) < 1e-12


def test_invalid_masses_are_blocked():
    ref = coordinates()
    with pytest.raises(ValidationError):
        mass_weighted_rmsd(ref, ref, [0,0,0,0], [0,1,2], [3])


def test_writer_preserves_time_and_ligand_pose_drift(tmp_path, monkeypatch):
    mda = pytest.importorskip("MDAnalysis")
    from analysis.first_frame_rmsd import write_first_frame_rmsd
    universe = mda.Universe.empty(4, trajectory=True)
    universe.add_TopologyAttr("masses", [12, 14, 16, 32])
    frames = np.array([coordinates(), coordinates()])
    frames[1, 3, 0] += 3
    universe.load_new(frames, order="fac", dt=400)
    # Reader identity stays fixed; set actual timestamp offset in its timestep.
    original = universe.trajectory._read_next_timestep
    def next_frame(ts=None):
        frame = original(ts)
        frame.time = 50200 + frame.frame * 400
        return frame
    monkeypatch.setattr(universe.trajectory, "_read_next_timestep", next_frame)
    monkeypatch.setattr(mda, "Universe", lambda *args: universe)
    index = tmp_path / "index.ndx"
    index.write_text("[ Backbone ]\n1 2 3\n[ Ligand ]\n4\n")
    output = tmp_path / "rmsd.xvg"
    evidence = write_first_frame_rmsd(tmp_path / "topol.tpr", tmp_path / "effective.xtc",
                                     index, output, "Backbone", "Ligand")
    data = np.loadtxt(output, comments="@")
    assert data[0, 0] == 50200
    assert abs(data[0, 1]) < 1e-12
    assert data[1, 1] == pytest.approx(0.3)
    assert evidence["weighting"] == "mass"
