from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workflow.environment import find_gromacs
from workflow.quality_control import scan_text


class EnvironmentQualityTests(unittest.TestCase):
    @patch("workflow.environment.shutil.which")
    def test_gromacs_serial_then_mpi_detection(self, which) -> None:
        which.side_effect = lambda name: "/usr/bin/gmx_mpi" if name == "gmx_mpi" else None
        self.assertEqual(find_gromacs(), "gmx_mpi")

    def test_quality_signatures(self) -> None:
        findings = scan_text("LINCS WARNING\nParticle coordinate is nan\n", "md.log")
        self.assertEqual({item["level"] for item in findings}, {"WARNING", "FATAL"})


if __name__ == "__main__":
    unittest.main()

