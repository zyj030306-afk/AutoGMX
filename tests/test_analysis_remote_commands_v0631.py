"""Regression for command contracts observed on remote GROMACS 2025.1."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.standalone import ALL_ANALYSES
from analysis.standard import run_standard_analyses
from test_analysis_standard_v0524 import _inputs, _Runner


class _CommandContractRunner(_Runner):
    def __init__(self, *, missing_total=False):
        super().__init__()
        self.records = []
        self.missing_total = missing_total

    def run(self, command, **kwargs):
        argv = list(map(str, command))
        self.records.append((argv, kwargs.get("stdin"), kwargs.get("required_inputs", ())))
        invalid_group = argv[1] == "gyrate" and "-sel" in argv and "-n" not in argv
        invalid_energy = argv[1] == "energy" and (
            kwargs.get("stdin") != "Total-Energy\n0\n" or self.missing_total)
        if invalid_group or invalid_energy:
            return SimpleNamespace(returncode=1, stdout="", stderr="Group or energy term not found")
        return super().run(command, **kwargs)


@pytest.mark.parametrize("backend", ["modern", "legacy-gyrate"])
def test_gyrate_custom_index_is_in_argv_inputs_and_provenance(tmp_path, backend):
    tpr, xtc, edr, index = _inputs(tmp_path)
    index.write_text("[ Protein ]\n1 2\n[ Complex ]\n1 2 3\n")
    options = {key: False for key in ALL_ANALYSES}
    options["gyration"] = True
    options["gromacs_analysis_features"] = {
        "gyrate_backend": backend, "gyrate_command": "gyrate",
        "pbc_disable_flags": {"gyrate": "-normpbc"},
    }
    runner = _CommandContractRunner()
    result = run_standard_analyses("gmx", tpr, xtc, None, index, tmp_path / "out",
                                  {"Protein": 1, "Complex": 2}, options, runner)
    assert len(result["produced"]) == 2
    for argv, stdin, inputs in runner.records:
        assert argv[argv.index("-n") + 1] == str(index)
        assert index in tuple(map(Path, inputs))
        assert "-normpbc" in argv
        assert stdin is None if backend == "modern" else stdin in ("1\n", "2\n")
    for trace in result["provenance"].values():
        argv = trace["parameters"]["actual_command"]["argv"]
        assert argv[argv.index("-n") + 1] == str(index)
        assert trace["metric"] == "mass-weighted radius of gyration"


@pytest.mark.parametrize("missing", [False, True])
def test_total_energy_uses_exact_recorded_term_or_remains_failed(tmp_path, missing):
    tpr, xtc, edr, index = _inputs(tmp_path)
    options = {key: False for key in ALL_ANALYSES}
    options["total_energy"] = True
    runner = _CommandContractRunner(missing_total=missing)
    result = run_standard_analyses("gmx", tpr, xtc, edr, index, tmp_path / "out",
                                  {"System": 0, "Protein": 1}, options, runner)
    record = next(record for record in runner.records if record[0][1] == "energy"
                  and Path(record[0][record[0].index("-o") + 1]).name == "total_energy.xvg")
    assert record[1] == "Total-Energy\n0\n"
    outcome = next(item for item in result["analysis_outcomes"] if item["target"] == "total_energy")
    assert outcome["status"] == ("failed" if missing else "produced")
    assert len(result["produced"]) == (0 if missing else 1)
