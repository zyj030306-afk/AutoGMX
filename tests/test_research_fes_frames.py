import math

import numpy as np
import pytest

from analysis.research_fes_frames import load_surface, read_colvar, select_fes_sample
from workflow.errors import ValidationError


def test_periodic_surface_interpolates_across_seam_and_selects_saved_frames(tmp_path):
    grid = tmp_path / "fes.dat"
    grid.write_text("#! FIELDS angle file.free der_angle\n#! SET min_angle -pi\n#! SET max_angle pi\n"
                    "#! SET periodic_angle true\n"
                    "-3.141592654 0 0\n-1.570796327 2 0\n0 4 0\n1.570796327 2 0\n", encoding="ascii")
    colvar = tmp_path / "COLVAR"
    colvar.write_text("#! FIELDS time angle meta.bias\n0 2.9 0\n1 3.141591 0\n2 3.2 0\n3 2.2 0\n", encoding="ascii")
    fields, periodic, surface = load_surface(grid, ["rad"])
    rows = read_colvar(colvar, fields)
    times = np.array([0, 2, 3])
    # The closest-to-minimum COLVAR record at 1 ps has no saved coordinates.
    result = select_fes_sample(surface, periodic, rows, times, bounds=None, max_energy=None, tolerance=.001)
    assert result[:2] == (1, 2)
    assert result[2][0] == pytest.approx(3.2 - 2 * math.pi)
    assert result[3] == pytest.approx((3.2 - math.pi) / (math.pi / 2) * 2)
    assert result[4:] == (3, 3)
    result = select_fes_sample(surface, periodic, rows, times, bounds=[(2, 3)], max_energy=None, tolerance=.001)
    assert result[:2] == (0, 0)
    with pytest.raises(ValidationError, match="没有对应"):
        select_fes_sample(surface, periodic, rows, times, bounds=[(1, 2)], max_energy=None, tolerance=.001)
    with pytest.raises(ValidationError, match="不唯一"):
        select_fes_sample(surface, periodic, rows, times, bounds=None, max_energy=None, tolerance=1)
