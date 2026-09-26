import json
import numpy as np
import pytest
from analysis.trajectory import capture_effective_first_frame


def write_trajectory(path, times):
    mda = pytest.importorskip("MDAnalysis")
    universe = mda.Universe.empty(3, trajectory=True)
    with mda.Writer(str(path), n_atoms=3) as writer:
        for i, time in enumerate(times):
            universe.atoms.positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1+i, 0]], dtype=np.float32)
            universe.trajectory.ts.time = time
            writer.write(universe.atoms)


def test_exact_index_zero_not_requested_time(tmp_path):
    trajectory = tmp_path / "effective.trr"
    write_trajectory(trajectory, [50200, 50600])
    path = capture_effective_first_frame(trajectory, tmp_path, requested_start_ps=50000)
    metadata = json.loads(path.read_text())
    assert metadata["actual_first_frame_time_ps"] == 50200
    assert metadata["requested_start_ps"] == 50000
    assert metadata["frame_count"] == 2
    with np.load(metadata["reference_artifact"]) as reference:
        assert float(reference["time_ps"]) == 50200
        np.testing.assert_array_equal(reference["positions"], [[0, 0, 0], [1, 0, 0], [0, 1, 0]])


def test_sampling_policy_changes_reference_identity(tmp_path):
    trajectory = tmp_path / "effective.trr"
    write_trajectory(trajectory, [0, 10])
    first = json.loads(capture_effective_first_frame(trajectory, tmp_path, frame_stride=1).read_text())
    second = json.loads(capture_effective_first_frame(trajectory, tmp_path, frame_stride=2).read_text())
    assert first["frame_sequence_identity"] != second["frame_sequence_identity"]
    assert first["acceptance_tolerance_nm"] is None
