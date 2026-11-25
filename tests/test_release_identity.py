from __future__ import annotations

import ast
import importlib.util
import json
import sys
import zipfile
from pathlib import Path

import app
from server import portable_bundle
import version
import workflow


ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"


def _load_packaging_module(name: str):
    path = PACKAGING / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"release_{name}_under_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


versioning = _load_packaging_module("versioning")
archives = _load_packaging_module("build_release_archives")
archive_payload = _load_packaging_module("archive_payload")


def test_archive_payload_generalizes_source_checkout_metadata(tmp_path: Path) -> None:
    report = tmp_path / "historical-report.md"
    report.write_text(
        "# Report\nSource tree: `C:\\Users\\analyst\\project\\AutoGMX`\n"
        "Other note: preserve this sentence.\n",
        encoding="utf-8",
    )

    payload = archive_payload.sanitized_archive_payload(report)

    assert payload is not None
    assert b"C:\\Users\\analyst" not in payload
    assert b"Source tree: `[local source checkout]`" in payload
    assert b"Other note: preserve this sentence." in payload


def test_archive_payload_redacts_machine_local_gromacs_binary_path(tmp_path: Path) -> None:
    report = tmp_path / "runtime-audit.md"
    report.write_text(
        "Configured binary: `/data/Software/gromacs-gpu-2020.3/bin/gmx_mpi`\n",
        encoding="utf-8",
    )
    payload = archive_payload.sanitized_archive_payload(report)
    assert payload is not None
    assert b"/data/Software" not in payload
    assert b"[configured GROMACS 2020.3 binary path]" in payload


def test_archive_payload_generalizes_historical_absolute_paths(tmp_path: Path) -> None:
    report = tmp_path / "historical-paths.md"
    report.write_text(
        "Input: `C:\\Users\\analyst name\\Desktop\\md.tpr`\n"
        "Runtime: `F:\\gromacsWin\\bin\\gmx.exe`\n"
        "WSL: `/home/analyst/miniforge3`\n",
        encoding="utf-8",
    )

    payload = archive_payload.sanitized_archive_payload(report)

    assert payload is not None
    assert b"analyst name" not in payload
    assert b"C:\\Users" not in payload
    assert b"F:\\gromacsWin" not in payload
    assert b"/home/analyst" not in payload
    assert b"[local Windows user home]\\Desktop\\md.tpr" in payload
    assert b"[local Windows drive]\\gromacsWin\\bin\\gmx.exe" in payload
    assert b"/home/[user]/miniforge3" in payload


def test_source_paths_exclude_generated_runtime_install_state(tmp_path: Path, monkeypatch) -> None:
    runtime = tmp_path / "runtime"
    (runtime / "install").mkdir(parents=True)
    source_asset = runtime / "runtime_source.py"
    source_asset.write_text("VALUE = 1\n", encoding="utf-8")
    local_state = runtime / "install" / "install-progress.json"
    local_state.write_text('{"workspace": "C:\\\\Users\\\\local"}', encoding="utf-8")
    monkeypatch.setattr(archives, "ROOT", tmp_path)

    selected = set(archives.source_paths())

    assert source_asset in selected
    assert local_state not in selected


def test_source_paths_ship_task_readiness_but_exclude_task_scratch_files(tmp_path, monkeypatch) -> None:
    module = tmp_path / "workflow" / "task_readiness.py"
    scratch = tmp_path / "workflow" / "task-probe.json"
    nested_scratch = tmp_path / "docs" / "task-scratch" / "report.md"
    for path in (module, scratch, nested_scratch):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture", encoding="utf-8")
    monkeypatch.setattr(archives, "ROOT", tmp_path)

    assert archives.source_paths() == [module]


def test_local_untracked_design_drafts_are_not_in_source_or_linux_payload() -> None:
    server_archives = _load_packaging_module("build_server_release")

    source = {path.relative_to(ROOT).as_posix() for path in archives.source_paths()}
    linux = {path.relative_to(ROOT).as_posix() for path in server_archives._included_files(ROOT)}
    drafts = {
        "docs/superpowers/plans/2026-09-29-v0627-gui-wheel-safe-controls.md",
        "docs/superpowers/plans/2026-09-29-v0627-persistent-analysis-resume.md",
        "docs/superpowers/plans/2026-09-30-comparison-provenance-p0.md",
    }
    assert not drafts & source
    assert not drafts & linux


def test_active_release_identity_is_synchronized() -> None:
    current = versioning.authoritative_version(ROOT)
    assert versioning.check_version_consistency(ROOT).ok
    assert (
        version.__version__
        == app.__version__
        == workflow.__version__
        == portable_bundle.BUNDLE_VERSION
        == current
    )


def test_source_archive_uses_active_release_identity(tmp_path: Path, monkeypatch) -> None:
    current = versioning.authoritative_version(ROOT)
    monkeypatch.setattr(archives, "DIST", tmp_path)

    output = archives.build_source_archive(current)

    prefix = f"AutoGMX-Source-v{current}"
    assert output.name == f"{prefix}.zip"
    checksum = output.with_suffix(output.suffix + ".sha256")
    assert checksum.read_text(encoding="ascii") == f"{archives.sha256(output)}  {output.name}\n"
    verified = archives.verify_source_archive(output, current)
    assert verified["version"] == current
    assert verified["sha256"] == archives.sha256(output)
    with zipfile.ZipFile(output) as archive:
        manifest_path = f"{prefix}/source-manifest.json"
        assert manifest_path in archive.namelist()
        manifest = json.loads(archive.read(manifest_path))
        markdown = [
            archive.read(name)
            for name in archive.namelist()
            if name.lower().endswith((".md", ".txt"))
        ]
    assert all(str(ROOT).encode("utf-8") not in payload for payload in markdown)
    assert manifest["version"] == current
    paths = {row["path"] for row in manifest["files"]}
    assert {
        "version.py",
        "pyproject.toml",
        "tests/test_release_identity.py",
        "docs/updates/ANALYSIS_V7_PRE_REPAIR_AUDIT.md",
        "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V7_REPORT.md",
        "docs/updates/RELEASE_NOTES_v0.6.18.md",
        "docs/updates/ANALYSIS_V8_PRE_REPAIR_AUDIT.md",
        "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V8_REPORT.md",
        "docs/updates/RELEASE_NOTES_v0.6.19.md",
        "docs/updates/ANALYSIS_V9_PRE_REPAIR_AUDIT.md",
        "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V9_REPORT.md",
        "docs/updates/RELEASE_NOTES_v0.6.20.md",
        "docs/updates/ANALYSIS_V10_PRE_REPAIR_AUDIT.md",
        "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V10_REPORT.md",
        "docs/updates/RELEASE_NOTES_v0.6.21.md",
        "docs/updates/ANALYSIS_V11_PRE_REPAIR_AUDIT.md",
        "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V11_REPORT.md",
        "docs/updates/RELEASE_NOTES_v0.6.22.md",
        "docs/updates/v0.6.22.md",
        "docs/updates/ANALYSIS_V12_PRE_REPAIR_AUDIT.md",
        "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V12_REPORT.md",
        "REAL_GROMACS_VALIDATION_CHECKLIST.md",
        "docs/updates/RELEASE_NOTES_v0.6.23.md",
        "docs/updates/v0.6.23.md",
        "docs/updates/GUI_CONTRACT_V13_PRE_REPAIR_AUDIT.md",
        "docs/updates/GUI_CONTRACT_V13_REPORT.md",
        "docs/updates/GUI_RUNTIME_VALIDATION_CHECKLIST.md",
        "docs/updates/RELEASE_NOTES_v0.6.24.md",
        "docs/updates/v0.6.24.md",
        "docs/updates/ANALYSIS_REUSE_V14_PRE_REPAIR_AUDIT.md",
        "docs/updates/ANALYSIS_INTERMEDIATE_REUSE_V14_REPORT.md",
        "docs/updates/PERFORMANCE_REUSE_V14_REPORT.md",
        "docs/updates/REAL_GROMACS_PERFORMANCE_VALIDATION_CHECKLIST.md",
        "docs/updates/RELEASE_NOTES_v0.6.25.md",
        "docs/updates/v0.6.25.md",
        "docs/updates/ANALYSIS_CLOSURE_V15_REPORT.md",
        "docs/updates/RELEASE_NOTES_v0.6.26.md",
        "docs/updates/v0.6.26.md",
        f"docs/updates/v{current}.md",
    } <= paths


def _fallback_values(path: Path) -> list[object]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    values: list[object] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        for statement in node.body:
            if not isinstance(statement, ast.Assign):
                continue
            if any(isinstance(target, ast.Name) and target.id == "__version__" for target in statement.targets):
                values.append(ast.literal_eval(statement.value))
    return values


def test_import_failure_fallbacks_cannot_impersonate_a_release() -> None:
    assert _fallback_values(ROOT / "app/__init__.py") == ["0+unknown"]
    assert _fallback_values(ROOT / "workflow/__init__.py") == ["0+unknown"]
