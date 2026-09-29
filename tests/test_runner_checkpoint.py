import json
from pathlib import Path
import sys
import tempfile
import unittest

from workflow.checkpoint import CheckpointStore
from workflow.errors import CommandExecutionError
from workflow.runner import CommandRunner


class RunnerCheckpointTests(unittest.TestCase):
    def test_command_output_and_jsonl_log(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "result.txt"
            runner = CommandRunner(root / "logs")
            runner.run(
                [sys.executable, "-c", "from pathlib import Path; Path('result.txt').write_text('ok', encoding='utf-8'); print('done')"],
                cwd=root,
                expected_outputs=[output],
            )
            self.assertEqual(output.read_text(encoding="utf-8"), "ok")
            record = json.loads((root / "logs" / "commands.log").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(record["returncode"], 0)
            self.assertIn("done", record["stdout"])

    def test_nonzero_exit_raises(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            runner = CommandRunner(Path(temporary) / "logs")
            with self.assertRaises(CommandExecutionError):
                runner.run([sys.executable, "-c", "raise SystemExit(7)"], cwd=Path(temporary))

    def test_dry_run_logs_only_safe_environment_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runner = CommandRunner(root / "logs", dry_run=True)
            runner.run(
                ["gmx", "mdrun", "-deffnm", "md"],
                cwd=root,
                env={
                    "GMX_CUDA_GRAPH": "0",
                    "FAKE_SECRET": "must-not-appear",
                },
            )

            serialized = (root / "logs" / "commands.log").read_text(
                encoding="utf-8",
            )
            record = json.loads(serialized.splitlines()[0])
            self.assertEqual(
                record["environment_overrides"],
                {"GMX_CUDA_GRAPH": "0"},
            )
            self.assertNotIn("FAKE_SECRET", serialized)
            self.assertNotIn("must-not-appear", serialized)

    def test_timeout_is_logged_with_partial_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runner = CommandRunner(root / "logs")
            with self.assertRaisesRegex(CommandExecutionError, "超时"):
                runner.run(
                    [
                        sys.executable,
                        "-u",
                        "-c",
                        "import time; print('started', flush=True); time.sleep(5)",
                    ],
                    cwd=root,
                    timeout=0.1,
                )
            record = json.loads(
                (root / "logs" / "commands.log").read_text(encoding="utf-8").splitlines()[0]
            )
            self.assertEqual(record["returncode"], 124)
            self.assertTrue(record["timed_out"])
            self.assertEqual(record["timeout_seconds"], 0.1)
            self.assertIn("started", record["stdout"])

    def test_checkpoint_honors_config_hash_and_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "x.dat"
            output.write_text("data", encoding="utf-8")
            store = CheckpointStore(root, {"a": 1})
            store.complete("step", [output])
            self.assertTrue(store.is_complete("step", [output]))
            self.assertFalse(CheckpointStore(root, {"a": 2}).is_complete("step", [output]))
            output.unlink()
            self.assertFalse(store.is_complete("step", [output]))

    def test_resume_reuses_unchanged_command_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "count.txt"
            command = [
                sys.executable,
                "-c",
                "from pathlib import Path; p=Path('count.txt'); "
                "p.write_text(str(int(p.read_text()) + 1) if p.exists() else '1')",
            ]
            runner = CommandRunner(root / "logs", resume=True)
            runner.run(command, cwd=root, expected_outputs=[output])
            resumed = runner.run(command, cwd=root, expected_outputs=[output])

            self.assertEqual(output.read_text(encoding="utf-8"), "1")
            self.assertTrue(resumed.diagnostics_available)
            self.assertEqual(runner.command_checkpoint_hits, 1)


if __name__ == "__main__":
    unittest.main()
