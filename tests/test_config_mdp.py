import unittest

from workflow.config import nsteps, time_to_ps, validate_config
from workflow.errors import ConfigurationError
from workflow.mdp import render_mdp, write_mdp_set
from workflow.workflow_templates import apply_workflow_template


def config() -> dict:
    return {
        "project": {"input_structure": "ignored.pdb"},
        "components": {"selected": ["component_1", "component_2"]},
        "environment": {
            "ph": 7.4,
            "buffer": {"explicit": False},
            "ions": {"NaCl_mM": 150, "KCl_mM": 0, "MgCl2_mM": 0, "CaCl2_mM": 0},
        },
        "forcefield": {"protein": "amber99sb-ildn", "ligand": "gaff2", "water": "tip3p"},
        "box": {"type": "dodecahedron", "distance_nm": 1.2},
        "simulation": {
            "temperature_K": 310, "pressure_bar": 1.0, "timestep_fs": 2,
            "nvt_time_ps": "500 ps", "npt_time_ps": "1 ns", "production_time_ns": "100 ns",
            "minimization_steps": 50000, "trajectory_interval_ps": 10, "energy_interval_ps": 2,
            "constraints": "h-bonds", "position_restraints": True, "random_seed": -1, "replicas": 1,
        },
    }


def test_quick_template_writes_only_enabled_mdp_stages(tmp_path):
    quick_config = apply_workflow_template(config(), "quick_check")
    files = write_mdp_set(quick_config, tmp_path)
    assert "heating" not in files
    assert "gen-vel                   = yes" in files["nvt"].read_text(encoding="utf-8")
    assert set(files) >= {"ions", "em", "nvt", "npt", "md"}


class ConfigMdpTests(unittest.TestCase):
    def test_time_conversion(self) -> None:
        self.assertEqual(time_to_ps("100 ps"), 100)
        self.assertEqual(time_to_ps("10 ns"), 10_000)
        self.assertEqual(time_to_ps("1 us"), 1_000_000)
        self.assertEqual(nsteps("10 ns", 2, default_unit="ns"), 5_000_000)

    def test_invalid_time(self) -> None:
        with self.assertRaises(ConfigurationError):
            time_to_ps("one fortnight")

    def test_forcefield_compatibility(self) -> None:
        data = config()
        validate_config(data, require_files=False)
        data["forcefield"] = {"protein": "charmm36m", "ligand": "gaff2", "water": "tip3p"}
        with self.assertRaises(ConfigurationError):
            validate_config(data, require_files=False)

    def test_mixed_salt_is_refused(self) -> None:
        data = config()
        data["environment"]["ions"]["MgCl2_mM"] = 5
        with self.assertRaises(ConfigurationError):
            validate_config(data, require_files=False)

    def test_replica_weighting_currently_requires_equal(self) -> None:
        data = config()
        data["analysis"] = {
            "combine_replicates": True,
            "generate_combined_replica_trajectory": True,
            "replica_weighting": "equal",
        }
        validate_config(data, require_files=False)
        data["analysis"]["replica_weighting"] = "frames"
        with self.assertRaisesRegex(ConfigurationError, "replica_weighting"):
            validate_config(data, require_files=False)

    def test_qm_target_must_be_among_selected_components(self) -> None:
        data = config()
        data["qm"] = {
            "enabled": True, "engine": "xtb", "target_component": "component_2",
            "method": "gfn2", "charge": -1, "unpaired_electrons": 0,
        }
        validate_config(data, require_files=False)
        data["qm"]["target_component"] = "component_3"
        with self.assertRaises(ConfigurationError):
            validate_config(data, require_files=False)

    def test_mdp_generation(self) -> None:
        text = render_mdp("md", config())
        self.assertIn("nsteps                    = 50000000", text)
        self.assertIn("pcoupl                    = Parrinello-Rahman", text)
        self.assertIn("coulombtype              = PME", text)
        self.assertIn("nstxout-compressed        = 5000", text)

    def test_gpu_autotuning_configuration_is_bounded(self) -> None:
        data = config()
        data["simulation"]["replicas"] = 3
        data["hardware"] = {
            "use_gpu": True,
            "gpu_target_percent": 100,
            "benchmark_goal": "throughput",
            "max_parallel_replicas": 2,
            "production_parallel_jobs": 1,
            "benchmark_cuda_graphs": True,
            "cuda_graphs": False,
        }
        validate_config(data, require_files=False)
        data["hardware"]["max_parallel_replicas"] = 3
        with self.assertRaises(ConfigurationError):
            validate_config(data, require_files=False)

    def test_cuda_graphs_requires_gpu_and_task_assignment_is_complete(self) -> None:
        data = config()
        data["hardware"] = {"use_gpu": False, "benchmark_cuda_graphs": True}
        with self.assertRaises(ConfigurationError):
            validate_config(data, require_files=False)
        data["hardware"] = {
            "use_gpu": True,
            "gpu_target_percent": 100,
            "gpu_task_assignment": {"nb": "gpu", "pme": "gpu"},
        }
        with self.assertRaises(ConfigurationError):
            validate_config(data, require_files=False)

    def test_charmm_cutoffs(self) -> None:
        data = config()
        data["forcefield"] = {"protein": "charmm36m", "ligand": "cgenff", "water": "tip3p"}
        text = render_mdp("npt", data)
        self.assertIn("vdw-modifier             = Force-switch", text)
        self.assertIn("rvdw                     = 1.2", text)


if __name__ == "__main__":
    unittest.main()
