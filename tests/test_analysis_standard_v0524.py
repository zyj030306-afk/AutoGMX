"""Per-ligand and per-energy-term GROMACS analysis commands (0.5.24)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from analysis.standalone import ALL_ANALYSES
from analysis.standard import run_standard_analyses


class _Runner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str]] = []

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(),
            env=None, timeout=None, allow_failure=False):
        self.calls.append([str(item) for item in command])
        self.envs.append(dict(env or {}))
        for output in expected_outputs:
            path = Path(output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("0 0.1\n1 0.2\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _inputs(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    paths = tuple(tmp_path / name for name in ("md.tpr", "md_fit.xtc", "md.edr", "index.ndx"))
    for path in paths:
        path.write_bytes(b"x")
    return paths  # type: ignore[return-value]


def test_each_detected_ligand_gets_separate_rmsd(tmp_path: Path) -> None:
    tpr, xtc, edr, index = _inputs(tmp_path)
    runner = _Runner()
    options = {name: False for name in ALL_ANALYSES}
    options["rmsd"] = True
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        {
            "Protein": 1, "Nucleic": None, "Backbone": 2, "C-alpha": 3,
            "Complex": 4, "Ligand": 5, "Ligand_LIG": 6, "Ligand_SUB": 7,
        },
        options, runner,
    )
    names = {Path(item).name for item in result["produced"]}
    assert "ligand_lig_after_protein_fit.xvg" in names
    assert "ligand_sub_after_protein_fit.xvg" in names
    assert "ligand_after_protein_fit.xvg" not in names  # aggregate would duplicate both scans


def test_thermodynamic_terms_are_extracted_independently(tmp_path: Path) -> None:
    tpr, xtc, edr, index = _inputs(tmp_path)
    runner = _Runner()
    options = {name: False for name in ALL_ANALYSES}
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        {
            "Protein": 1, "Nucleic": None, "Backbone": 2, "C-alpha": 3,
            "Complex": 4, "Ligand": None,
        },
        options, runner,
    )
    thermodynamic = {
        Path(item).name for item in result["produced"]
        if Path(item).parent.name == "thermodynamics"
    }
    assert thermodynamic == {
        "temperature.xvg", "pressure.xvg", "density.xvg", "potential_energy.xvg",
        "total_energy.xvg", "kinetic_energy.xvg", "volume.xvg", "conserved_energy.xvg",
    }
    energy_calls = [call for call in runner.calls if len(call) > 1 and call[1] == "energy"]
    assert len(energy_calls) == 8


class _HbondRunner(_Runner):
    def __init__(self, new_error: str) -> None:
        super().__init__()
        self.new_error = new_error

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(),
            env=None, timeout=None, allow_failure=False):
        argv = [str(item) for item in command]
        if len(argv) > 1 and argv[1] == "hbond":
            self.calls.append(argv)
            self.envs.append(dict(env or {}))
            return SimpleNamespace(returncode=1, stdout="", stderr=self.new_error)
        return super().run(
            command, cwd=cwd, stdin=stdin, required_inputs=required_inputs,
            expected_outputs=expected_outputs, env=env, timeout=timeout,
            allow_failure=allow_failure,
        )


def test_hbond_without_donors_or_acceptors_does_not_retry_legacy(tmp_path: Path) -> None:
    tpr, xtc, edr, index = _inputs(tmp_path)
    runner = _HbondRunner("group has no donors AND has no acceptors! Nothing to be done.")
    options = {name: False for name in ALL_ANALYSES}
    options.update({"hbond": True, "analysis_cpu_threads": 2})
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        {
            "Protein": 1, "Nucleic": None, "Backbone": 2, "C-alpha": 3,
            "Complex": 4, "Ligand": 5, "Ligand_L01": 6,
        },
        options, runner,
    )
    hbond_calls = [call for call in runner.calls if len(call) > 1 and call[1].startswith("hbond")]
    assert [call[1] for call in hbond_calls] == ["hbond"]
    assert any("no detectable donor or acceptor" in warning for warning in result["warnings"])
    assert result["analysis_cpu_threads"] == 2
    assert all(env.get("OMP_NUM_THREADS") == "2" for env in runner.envs)


def test_hbond_legacy_fallback_disables_merge_and_uses_cpu_threads(tmp_path: Path) -> None:
    tpr, xtc, edr, index = _inputs(tmp_path)
    runner = _HbondRunner("new selection implementation failed")
    options = {name: False for name in ALL_ANALYSES}
    options.update({"hbond": True, "analysis_cpu_threads": 3})
    run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        {
            "Protein": 1, "Nucleic": None, "Backbone": 2, "C-alpha": 3,
            "Complex": 4, "Ligand": 5, "Ligand_L01": 6,
        },
        options, runner,
    )
    legacy = next(call for call in runner.calls if len(call) > 1 and call[1] == "hbond-legacy")
    assert "-nomerge" in legacy
    assert legacy[legacy.index("-nthreads") + 1] == "3"
