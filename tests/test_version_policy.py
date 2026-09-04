from __future__ import annotations

import unittest

from config.version_policy import (
    MIN_GROMACS_YEAR, extract_gromacs_version, gromacs_release_year,
    is_supported_gromacs_version,
)


class VersionPolicyTests(unittest.TestCase):
    def test_gromacs_2020_and_later_are_supported(self):
        for version in ("2020", "2020.7", "2021.7", "2024.7", "2025.3", "2026.3", "2030.1-dev"):
            with self.subTest(version=version):
                self.assertTrue(is_supported_gromacs_version(version))

    def test_gromacs_before_2020_or_unparseable_is_rejected(self):
        for version in (None, "", "unknown", "2019.6", "2018.8"):
            with self.subTest(version=version):
                self.assertFalse(is_supported_gromacs_version(version))

    def test_policy_exposes_release_year(self):
        self.assertEqual(MIN_GROMACS_YEAR, 2020)
        self.assertEqual(gromacs_release_year("2026.3"), 2026)

    def test_labelled_version_parser_tolerates_spacing_and_custom_suffix(self):
        output = "Build information\n  GROMACS version:   2025.1-custom\nGPU support: CUDA"
        self.assertEqual(extract_gromacs_version(output), "2025.1-custom")


if __name__ == "__main__":
    unittest.main()
