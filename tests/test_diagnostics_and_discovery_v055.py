"""Failure diagnostics and ligand parameter auto-discovery (0.5.5)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from workflow.diagnostics import diagnose, last_failed_command, write_error_report
from workflow.param_discovery import discover_ligand_parameters, moleculetype_name


# --- diagnostics -----------------------------------------------------------

def test_diagnose_matches_known_patterns():
    ff = diagnose("Selected GROMACS force field is not installed: charmm36-jul2022.ff")
    assert any("力场" in item["cause"] for item in ff)
    lincs = diagnose("Fatal error: LINCS warning; Particle coordinate is nan")
    assert any("不稳定" in item["cause"] for item in lincs)
    family = diagnose("Incompatible force fields: GAFF2 into CHARMM36m")
    assert any("家族" in item["cause"] for item in family)
    duplicate = diagnose(
        "Selected components/co-solvent must use globally unique [ moleculetype ] names; "
        "duplicate name(s): L01"
    )
    assert any("相同" in item["cause"] and "0.5.52" in item["suggestion"] for item in duplicate)


def test_cufft_execution_failure_has_specific_recovery_diagnosis() -> None:
    message = """Command failed (exit 1): gmx mdrun
Fatal error:
cuFFT R2C execution failure (error code 6)
"""
    result = diagnose(message, include_fallback=False)
    assert result == [{
        "cause": "GPU PME 的 cuFFT 执行失败",
        "suggestion": (
            "有有效 .cpt 时从检查点继续；AutoGMX 0.6.09 会先显式关闭 CUDA Graphs，"
            "同类错误持续时改用 GPU 非键计算与 CPU PME/更新。全新启动且尚无任何 mdrun 输出时，"
            "程序会先归档失败产生的残留文件并安全地从头重试；若已有旧的部分输出而没有 .cpt，"
            "请点击“结束本次 MD／重新设置参数”，归档旧的 09_md 输出，关闭“正式/续跑 CUDA Graphs”，"
            "再从已验证的 NPT 复用并重新开始 MD。"
        ),
    }]


@pytest.mark.parametrize("command", [
    "gmx mdrun -deffnm md",
    r"C:\GROMACS\bin\gmx.exe mdrun -deffnm md",
    "/opt/gromacs/bin/gmx_mpi mdrun -deffnm md",
    "mpirun -np 4 gmx_mpi mdrun -deffnm md",
    "/usr/bin/mpirun -np 2 /opt/gromacs/bin/gmx_mpi mdrun -deffnm md",
    (r"'C:\Program Files\MPI\mpiexec.exe' -n 2 "
     r"'C:\Program Files\GROMACS\bin\gmx_mpi.exe' mdrun -deffnm md"),
])
def test_cufft_diagnosis_accepts_supported_mdrun_command_forms(command: str) -> None:
    result = diagnose(
        f"Command failed (exit 1): {command}\nFatal error:\nCUFFT_EXEC_FAILED during R2C",
        include_fallback=False,
    )
    assert [item["cause"] for item in result] == ["GPU PME 的 cuFFT 执行失败"]


@pytest.mark.parametrize("message", [
    "Command failed (exit 1): gmx grompp -f md.mdp\nFatal error: CUFFT_EXEC_FAILED",
    "Command failed (exit 1): echo cuFFT R2C execution failure (error code 6)",
])
def test_cufft_text_without_mdrun_command_is_not_specific(message: str) -> None:
    result = diagnose(message, include_fallback=False)
    assert all(item["cause"] != "GPU PME 的 cuFFT 执行失败" for item in result)


@pytest.mark.parametrize("message", [
    "Fatal error: CUDA error: invalid argument",
    "Fatal error: LINCS warning",
    "Fatal error: Particle coordinate is nan",
])
def test_unrelated_gpu_and_numerical_failures_are_not_cufft(message: str) -> None:
    result = diagnose(message, include_fallback=False)
    assert all(item["cause"] != "GPU PME 的 cuFFT 执行失败" for item in result)


def test_diagnose_fallback_toggle():
    assert diagnose("totally unrecognized text", include_fallback=False) == []
    fallback = diagnose("totally unrecognized text", include_fallback=True)
    assert len(fallback) == 1 and "未匹配" in fallback[0]["cause"]


def test_live_diagnose_ignores_successful_preflight_mentions_of_grompp():
    successful_preflight = json.dumps({
        "status": "PASS",
        "limitations": [
            "Missing heavy atoms and bond orders cannot be proven from coordinates alone; "
            "pdb2gmx/grompp are authoritative downstream checks."
        ],
        "wsl": {"available": True, "error": None},
    })
    assert diagnose(
        successful_preflight,
        include_fallback=False,
        require_failure_evidence=True,
    ) == []


def test_live_diagnose_still_reports_real_grompp_failure():
    message = (
        "Command failed (exit 1): gmx grompp -f ions.mdp\n"
        "Fatal error: Residue 'HET' not found in residue topology database"
    )
    result = diagnose(message, include_fallback=False, require_failure_evidence=True)
    assert any("grompp" in item["cause"] for item in result)


def test_windows_control_c_exit_is_not_reported_as_cuda_failure():
    result = diagnose(
        "Command failed (exit 3221225786): wsl bash -lc acpype -i ligand.mol2",
        include_fallback=False,
        require_failure_evidence=True,
    )
    assert any("终止" in item["cause"] for item in result)
    assert all("CUDA 失败" not in item["cause"] for item in result)


def test_missing_legacy_preion_snapshot_has_safe_resume_diagnosis():
    result = diagnose(
        "Cannot safely reconstruct the topology before solvation. "
        "Restore 02_topology/topol_preion.top or start a new project directory."
    )
    assert any("拓扑快照" in item["cause"] for item in result)
    assert any("0.5.80" in item["suggestion"] for item in result)


def test_gromacs_boolean_append_help_misparse_has_upgrade_diagnosis():
    result = diagnose(
        "The selected GROMACS mdrun help does not expose both -cpi and -append; "
        "refusing an unsafe checkpoint continuation"
    )
    assert any("布尔参数" in item["cause"] for item in result)
    assert any("0.5.81" in item["suggestion"] and ".cpt" in item["suggestion"] for item in result)


def test_all_benchmark_failures_have_nonblocking_resume_diagnosis():
    result = diagnose("全部 GROMACS 性能测速组合均失败；请检查 gromacs_benchmark.md")
    assert any("短测速" in item["cause"] for item in result)
    assert any("0.5.82" in item["suggestion"] and ".cpt" in item["suggestion"] for item in result)


def test_early_resetstep_pme_tuning_failure_has_gpu_fix_diagnosis():
    result = diagnose(
        "Fatal error: PME tuning was still active when attempting to reset mdrun "
        "counters at step 400. Try resetting counters later. resethandler.cpp"
    )
    assert any("PME 自动调优" in item["cause"] for item in result)
    assert any("0.5.87" in item["suggestion"] and "-resetstep" in item["suggestion"] for item in result)


def test_heme_route_failures_have_actionable_diagnoses():
    cases = (
        ("MCPB.py missing executable", "工具链"),
        ("Configured Gaussian executable is missing", "QM 程序"),
        ("QM/MM base MM topology is not available", "基础 MM 拓扑"),
        ("The selected GROMACS build explicitly disables CP2K QM/MM", "CP2K"),
        ("Legacy QM/MM bundle points production at the 10-step smoke test", "冒烟 TPR"),
        ("Complete-system MCPB topology cannot yet be safely merged with ordinary ligand", "额外溶质"),
    )
    for message, expected in cases:
        result = diagnose(message, include_fallback=False)
        assert result and any(expected in item["cause"] for item in result), message


def test_last_failed_command(tmp_path):
    log = tmp_path / "commands.log"
    log.write_text(
        json.dumps({"command": ["gmx", "grompp"], "returncode": 0, "stdout": "ok"}) + "\n"
        + json.dumps({"command": ["gmx", "mdrun"], "returncode": 1, "stderr": "LINCS warning"}) + "\n",
        encoding="utf-8",
    )
    failed = last_failed_command(log)
    assert failed is not None and failed["command"] == ["gmx", "mdrun"]


def test_write_error_report(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "commands.log").write_text(
        json.dumps({"command": ["gmx", "grompp", "-f", "md.mdp"], "returncode": 1,
                    "stderr": "Fatal error: number of coordinates in coordinate file does not match topology"}) + "\n",
        encoding="utf-8",
    )
    report = write_error_report(
        tmp_path, stage="prepare", error_type="CommandExecutionError",
        message="Command failed (exit 1): gmx grompp ... atomtype conflict",
        commands_log=logs / "commands.log",
    )
    assert report.is_file()
    text = report.read_text(encoding="utf-8")
    assert "错误报告" in text and "grompp" in text
    assert "coordinates in coordinate file" in text  # last failed command output embedded


# --- parameter discovery ---------------------------------------------------

def _write_itp(path: Path, molecule: str) -> None:
    path.write_text(
        f"[ moleculetype ]\n; name nrexcl\n{molecule} 3\n\n[ atoms ]\n"
        "1 c3 1 LIG C1 1 0.0 12.011\n",
        encoding="utf-8",
    )


def test_moleculetype_name(tmp_path):
    itp = tmp_path / "x.itp"
    _write_itp(itp, "LIG")
    assert moleculetype_name(itp) == "LIG"


def test_discover_by_moleculetype_with_paired_gro(tmp_path):
    pdb = tmp_path / "complex.pdb"
    pdb.write_text("REMARK\n", encoding="utf-8")
    _write_itp(tmp_path / "LIG.itp", "LIG")
    (tmp_path / "LIG.gro").write_text("LIG\n1\n    1LIG     C1    1   0.000   0.000   0.000\n1 1 1\n", encoding="utf-8")
    found = discover_ligand_parameters("LIG", pdb, aliases=["LIG"])
    assert found is not None
    assert found["matched_moleculetype"] is True
    assert Path(found["itp"]).name == "LIG.itp"
    assert found["gro"] is not None and Path(found["gro"]).name == "LIG.gro"


def test_discover_by_filename_in_params_subdir(tmp_path):
    pdb = tmp_path / "complex.pdb"
    pdb.write_text("REMARK\n", encoding="utf-8")
    params = tmp_path / "params"
    params.mkdir()
    _write_itp(params / "ABC.itp", "ZZZ")  # moleculetype differs, filename matches
    found = discover_ligand_parameters("ABC", pdb)
    assert found is not None
    assert Path(found["itp"]).name == "ABC.itp"
    assert found["matched_moleculetype"] is False


def test_discover_returns_none_when_absent(tmp_path):
    pdb = tmp_path / "complex.pdb"
    pdb.write_text("REMARK\n", encoding="utf-8")
    _write_itp(tmp_path / "other.itp", "OTHER")
    assert discover_ligand_parameters("LIG", pdb) is None
