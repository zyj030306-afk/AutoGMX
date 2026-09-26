from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workflow.progress import (
    collect_preparation_activity,
    collect_historical_throughput,
    collect_simulation_progress,
    estimate_remaining_from_throughput,
    estimate_remaining_seconds,
    format_physical_time,
    format_wall_time,
    parse_gpu_offload,
    parse_gpu_offload_text,
    parse_gpu_task_summary,
    parse_gpu_task_summary_text,
    parse_performance_ns_per_day_text,
    parse_mdrun_progress,
    parse_mdrun_progress_text,
    reconcile_simulation_progress,
)


class ProgressTests(unittest.TestCase):
    def test_last_gromacs_step_time_record(self) -> None:
        text = """
           Step           Time
              0        0.00000
           Step           Time
          12500       25.00000
        """
        point = parse_mdrun_progress_text(text)
        self.assertIsNotNone(point)
        self.assertEqual(point.step, 12_500)
        self.assertEqual(point.time_ps, 25.0)

    def test_collects_current_stage_and_aggregate_time(self) -> None:
        config = {"simulation": {
            "timestep_fs": 2, "minimization_steps": 100,
            "nvt_time_ps": "10 ps", "npt_time_ps": "20 ps",
            "production_time_ns": "0.1 ns", "replicas": 1,
        }}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for suffix in ("gro", "edr"):
                path = root / "06_em" / f"em.{suffix}"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("done", encoding="utf-8")
                path = root / "07_nvt" / f"nvt.{suffix}"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("done", encoding="utf-8")
            log = root / "08_npt" / "npt.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("Step           Time\n5000          10.000\n", encoding="utf-8")
            progress = collect_simulation_progress(root, config)
        self.assertEqual(progress.stage, "npt")
        self.assertEqual(progress.stage_completed_ps, 10.0)
        self.assertEqual(progress.stage_total_ps, 20.0)
        self.assertEqual(progress.aggregate_completed_ps, 20.0)
        self.assertEqual(progress.aggregate_total_ps, 130.0)
        self.assertGreater(progress.percent, 0)
        self.assertLess(progress.percent, 100)

    def test_time_formatting(self) -> None:
        self.assertIn("2.5 ns", format_physical_time(2500))
        self.assertIn("2.5e-09 秒", format_physical_time(2500))
        self.assertEqual(format_wall_time(3661), "01:01:01")

    def test_preparation_activity_identifies_cpu_only_acpype(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            logs = root / "logs"
            logs.mkdir()
            (logs / "workflow.log").write_text(
                "2026-07-22 09:52:12,622 INFO autogmx.commands: RUN "
                "cwd=C:\\project command=wsl bash -lc 'acpype -i ligand.mol2'\n",
                encoding="utf-8",
            )
            activity = collect_preparation_activity(root)
        self.assertIsNotNone(activity)
        self.assertEqual(activity.resource, "CPU")
        self.assertIn("ACPYPE", activity.label)
        self.assertEqual(activity.typical_max_seconds, 1800.0)

    def test_eta_uses_recent_percent_rate(self) -> None:
        eta = estimate_remaining_seconds([(0.0, 10.0), (60.0, 20.0)], 20.0)
        self.assertAlmostEqual(eta, 480.0)
        self.assertIsNone(estimate_remaining_seconds([(0.0, 10.0)], 10.0))

    def test_eta_falls_back_to_persisted_aggregate_throughput(self) -> None:
        # 5 ns remain at 100 ns/day: 0.05 day = 72 minutes.
        eta = estimate_remaining_from_throughput(5_000.0, 10_000.0, 100.0)
        self.assertAlmostEqual(eta, 4320.0)
        self.assertEqual(
            estimate_remaining_from_throughput(10_000.0, 10_000.0, 100.0),
            0.0,
        )
        self.assertIsNone(estimate_remaining_from_throughput(0.0, 10_000.0, None))
        self.assertIsNone(estimate_remaining_from_throughput(0.0, 10_000.0, 0.0))

    def test_eta_can_reuse_completed_md_or_npt_performance(self) -> None:
        self.assertEqual(
            parse_performance_ns_per_day_text(
                "Performance: 80.0 0.3\nPerformance: 125.5 0.191\n"
            ),
            125.5,
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            npt = root / "08_npt" / "replica_001" / "npt.log"
            npt.parent.mkdir(parents=True)
            npt.write_text("Performance: 100.0 0.24\n", encoding="utf-8")
            self.assertEqual(collect_historical_throughput(root), 100.0)
            md = root / "09_md" / "replica_001" / "md.log"
            md.parent.mkdir(parents=True)
            md.write_text("Performance: 240.0 0.10\n", encoding="utf-8")
            self.assertEqual(collect_historical_throughput(root), 240.0)

    def test_gpu_offload_confirmation(self) -> None:
        self.assertTrue(parse_gpu_offload_text(
            "On host test 1 GPU selected for this run.\nMapping of GPU IDs to GPU tasks"
        ))
        self.assertFalse(parse_gpu_offload_text("Fatal error: no compatible GPU was detected"))
        self.assertIsNone(parse_gpu_offload_text("Using 8 OpenMP threads"))

    def test_gpu_task_summary_distinguishes_gpu_and_cpu_work(self) -> None:
        summary = parse_gpu_task_summary_text(
            "PP tasks will do (non-perturbed) short-ranged and most bonded interactions on the GPU\n"
            "PP task will update and constrain coordinates on the CPU\n"
            "PME tasks will do all aspects on the GPU\n"
        )
        self.assertEqual(summary, "GPU=短程非键合/键合/PME；CPU=坐标更新/约束")

    def test_growing_log_permission_error_is_transient(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / "md.log"
            log.write_text(
                "Step           Time\n5000          10.000\n",
                encoding="utf-8",
            )
            with patch.object(
                Path, "open", side_effect=PermissionError(13, "Permission denied"),
            ):
                self.assertIsNone(parse_mdrun_progress(log))
                self.assertIsNone(parse_gpu_offload(log))
                self.assertIsNone(parse_gpu_task_summary(log))

    def test_locked_log_tick_keeps_last_monotonic_progress(self) -> None:
        config = {"simulation": {
            "timestep_fs": 2, "minimization_steps": 100,
            "nvt_time_ps": "10 ps", "npt_time_ps": "20 ps",
            "production_time_ns": "0.1 ns", "replicas": 1,
        }}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for stage, directory in (("em", "06_em"), ("nvt", "07_nvt")):
                for suffix in ("gro", "edr"):
                    path = root / directory / f"{stage}.{suffix}"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("done", encoding="utf-8")
            log = root / "08_npt" / "npt.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("Step           Time\n5000          10.000\n", encoding="utf-8")
            previous = collect_simulation_progress(root, config)
            with patch.object(
                Path, "open", side_effect=PermissionError(13, "Permission denied"),
            ):
                unreadable_tick = collect_simulation_progress(root, config)
        snapshot, stale = reconcile_simulation_progress(previous, unreadable_tick)
        self.assertTrue(stale)
        self.assertEqual(snapshot.stage_step, previous.stage_step)
        self.assertEqual(snapshot.percent, previous.percent)
        self.assertEqual(snapshot.log_read_status, "temporarily_unreadable")

    def test_configuration_errors_are_not_hidden_as_file_locks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(ValueError):
                collect_simulation_progress(
                    Path(temporary), {"simulation": {"timestep_fs": "invalid"}},
                )


if __name__ == "__main__":
    unittest.main()
