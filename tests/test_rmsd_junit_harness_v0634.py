"""Bounded xunit2 regressions; dummy evidence validates recording only."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


_REPOSITORY = Path(__file__).resolve().parents[1]
_OWNER = (
    "test_first_frame_rmsd_gromacs_equivalence.py::"
    "test_python_engine_matches_gmx_rms_over_the_full_series"
)
_DUMMY_RESULT = {
    "recording_only": True,
    "REAL_GMX_RMS_EQUIVALENCE": "NOT RUN",
    "note": "unit-only <recording> & JSON",
    "values": [1, None, "µ"],
}


def _run_child_pytest(tmp_path: Path, node: str) -> tuple[subprocess.CompletedProcess, ET.Element]:
    env = os.environ.copy()
    for name in (
        "AUTOGMX_GMX",
        "AUTOGMX_RMSD_FIXTURE_TPR",
        "AUTOGMX_RMSD_FIXTURE_XTC",
        "AUTOGMX_RMSD_EQUIVALENCE_CALIBRATION",
        "PYTEST_ADDOPTS",
        "PYTEST_PLUGINS",
    ):
        env.pop(name, None)
    # A non-executable path reaches the missing-fixture guard without using gmx.
    env["AUTOGMX_GMX"] = str(tmp_path / "not-a-real-gmx.exe")
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for name, directory in (
        ("TEMP", "tmp"),
        ("TMP", "tmp"),
        ("PYTHONPYCACHEPREFIX", "bytecode"),
        ("MPLCONFIGDIR", "matplotlib"),
        ("NUMBA_CACHE_DIR", "numba"),
        ("XDG_CACHE_HOME", "cache"),
    ):
        path = tmp_path / directory
        path.mkdir(exist_ok=True)
        env[name] = str(path)
    xml_path = tmp_path / "child-results.xml"
    command = [
        sys.executable, "-B", "-m", "pytest", node,
        "-c", str(_REPOSITORY / "pyproject.toml"),
        "-q", "-o", "junit_family=xunit2",
        "--junitxml", str(xml_path),
        "--basetemp", str(tmp_path / "child-basetemp"),
        "-o", f"cache_dir={tmp_path / 'pytest-cache'}",
        "-W", "error::pytest.PytestWarning",
    ]
    (tmp_path / "child-command.json").write_text(
        json.dumps(command, indent=2) + "\n", encoding="utf-8",
    )
    completed = subprocess.run(
        command, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60,
    )
    (tmp_path / "child-stdout.txt").write_text(completed.stdout, encoding="utf-8")
    (tmp_path / "child-stderr.txt").write_text(completed.stderr, encoding="utf-8")
    assert xml_path.is_file(), completed.stdout + completed.stderr
    return completed, ET.parse(xml_path).getroot()


def test_missing_real_inputs_remain_skip_under_xunit2(tmp_path: Path) -> None:
    module = _REPOSITORY / "tests" / "test_first_frame_rmsd_gromacs_equivalence.py"
    completed, root = _run_child_pytest(
        tmp_path, f"{module}::test_python_engine_matches_gmx_rms_over_the_full_series",
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    suites = root.findall("testsuite")
    assert len(suites) == 1
    suite = suites[0]
    assert {key: suite.get(key) for key in ("tests", "skipped", "failures", "errors")} == {
        "tests": "1", "skipped": "1", "failures": "0", "errors": "0",
    }
    cases = suite.findall("testcase")
    assert len(cases) == 1
    skipped = cases[0].find("skipped")
    assert skipped is not None
    assert "REAL_GMX_RMS_EQUIVALENCE = NOT RUN: real TPR/XTC fixture unavailable" in (
        skipped.get("message", "")
    )
    assert root.findall(".//testcase/properties") == []
    assert root.findall(".//property[@name='rmsd_gromacs_equivalence']") == []
    assert list(tmp_path.rglob("rmsd_gromacs_equivalence.json")) == []


def test_recording_only_evidence_roundtrips_at_suite_level(tmp_path: Path) -> None:
    child_module = tmp_path / "test_recording_only.py"
    child_module.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(_REPOSITORY / 'tests')!r})\n"
        "from test_first_frame_rmsd_gromacs_equivalence import _record_equivalence_evidence\n"
        "\n"
        "def test_recording_only(tmp_path, record_testsuite_property):\n"
        f"    result = {_DUMMY_RESULT!r}\n"
        "    _record_equivalence_evidence(tmp_path, result, record_testsuite_property)\n",
        encoding="utf-8",
    )
    completed, root = _run_child_pytest(tmp_path, str(child_module))
    assert completed.returncode == 0, completed.stdout + completed.stderr
    suites = root.findall("testsuite")
    assert len(suites) == 1
    suite = suites[0]
    assert {key: suite.get(key) for key in ("tests", "skipped", "failures", "errors")} == {
        "tests": "1", "skipped": "0", "failures": "0", "errors": "0",
    }
    assert root.findall(".//testcase/properties") == []
    properties = suite.findall("properties/property")
    assert len(properties) == 1
    assert properties[0].get("name") == "rmsd_gromacs_equivalence"
    recorded = json.loads(properties[0].attrib["value"])
    evidence_path = Path(recorded["evidence_path"])
    assert evidence_path.is_relative_to(tmp_path / "child-basetemp")
    assert evidence_path.name == "rmsd_gromacs_equivalence.json"
    assert evidence_path.is_file()
    assert recorded == {
        "test_owner": _OWNER,
        "evidence_path": str(evidence_path),
        "result": _DUMMY_RESULT,
    }
    assert json.loads(evidence_path.read_text(encoding="utf-8")) == _DUMMY_RESULT
    assert list(tmp_path.rglob("rmsd_gromacs_equivalence.json")) == [evidence_path]
