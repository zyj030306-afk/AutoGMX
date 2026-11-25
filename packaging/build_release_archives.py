#!/usr/bin/env python3
"""Build reviewed Windows and source release archives with SHA256 files."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

try:
    from .versioning import (
        VersionSyncError,
        authoritative_version,
        prepare_release_version,
    )
except ImportError:  # script/module execution from the packaging directory
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from versioning import (  # type: ignore[no-redef]
        VersionSyncError,
        authoritative_version,
        prepare_release_version,
    )
try:
    from .archive_payload import sanitized_archive_payload
except ImportError:  # script/module execution from the packaging directory
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from archive_payload import sanitized_archive_payload  # type: ignore[no-redef]


ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
SOURCE_DIRS = (
    ".github", "analysis", "app", "compatibility", "config", "configs", "docs", "environment", "examples", "installer",
    "packaging", "runtime", "server", "templates", "tests", "vendor", "virtualization", "workflow",
)
SOURCE_FILES = (
    ".dockerignore", ".gitattributes", "AGENTS.md", "Dockerfile", "docker-compose.yml", "autogmx_wsl.py",
    "environment-python.yml",
    "environment-python-win.yml", "environment.yml", "exe_bootstrap.py",
    "build-windows-exe.ps1", "Build-AutoGMX-Windows.bat", "Build-AutoGMX-Releases.bat", "install.py",
    "install.ps1", "install.sh", "INSTALLATION.md", "launcher.py", "md_workflow.py", "uninstall.py",
    "docs/updates/MODIFICATION_NOTES.md", "docs/updates/MODIFIED_FILES_V0570.md", "docs/updates/PYTHON_TEST_REPORT_V0570.md",
    "docs/updates/MODIFIED_FILES_V0571.md", "docs/updates/PYTHON_TEST_REPORT_V0571.md",
    "docs/updates/MODIFIED_FILES_V0572.md", "docs/updates/PYTHON_TEST_REPORT_V0572.md",
    "docs/updates/MODIFIED_FILES_V0573.md", "docs/updates/PYTHON_TEST_REPORT_V0573.md",
    "docs/updates/MODIFIED_FILES_V0574.md", "docs/updates/PYTHON_TEST_REPORT_V0574.md",
    "docs/updates/MODIFIED_FILES_V0575.md", "docs/updates/PYTHON_TEST_REPORT_V0575.md",
    "docs/updates/MODIFIED_FILES_V0576.md", "docs/updates/PYTHON_TEST_REPORT_V0576.md",
    "docs/updates/MODIFIED_FILES_V0577.md", "docs/updates/PYTHON_TEST_REPORT_V0577.md",
    "docs/updates/MODIFIED_FILES_V0578.md", "docs/updates/PYTHON_TEST_REPORT_V0578.md",
    "docs/updates/MODIFIED_FILES_V0579.md", "docs/updates/PYTHON_TEST_REPORT_V0579.md",
    "docs/updates/MODIFIED_FILES_V0580.md", "docs/updates/PYTHON_TEST_REPORT_V0580.md",
    "docs/updates/MODIFIED_FILES_V0581.md", "docs/updates/PYTHON_TEST_REPORT_V0581.md",
    "docs/updates/MODIFIED_FILES_V0582.md", "docs/updates/PYTHON_TEST_REPORT_V0582.md",
    "docs/updates/MODIFIED_FILES_V0583.md", "docs/updates/PYTHON_TEST_REPORT_V0583.md",
    "docs/updates/MODIFIED_FILES_V0584.md", "docs/updates/PYTHON_TEST_REPORT_V0584.md",
    "docs/updates/MODIFIED_FILES_V0585.md", "docs/updates/PYTHON_TEST_REPORT_V0585.md",
    "docs/updates/MODIFIED_FILES_V0586.md", "docs/updates/PYTHON_TEST_REPORT_V0586.md",
    "docs/updates/MODIFIED_FILES_V0587.md", "docs/updates/PYTHON_TEST_REPORT_V0587.md",
    "docs/updates/MODIFIED_FILES_V0588.md", "docs/updates/PYTHON_TEST_REPORT_V0588.md",
    "docs/updates/MODIFIED_FILES_V0589.md", "docs/updates/PYTHON_TEST_REPORT_V0589.md",
    "docs/updates/MODIFIED_FILES_V0590.md", "docs/updates/PYTHON_TEST_REPORT_V0590.md",
    "docs/updates/MODIFIED_FILES_V0591.md",
    "docs/updates/MODIFIED_FILES_V0592.md",
    "docs/updates/MODIFIED_FILES_V0593.md",
    "docs/updates/MODIFIED_FILES_V0594.md", "docs/updates/PYTHON_TEST_REPORT_V0594.md",
    "docs/updates/MODIFIED_FILES_V0595.md", "docs/updates/PYTHON_TEST_REPORT_V0595.md",
    "docs/updates/MODIFIED_FILES_V0596.md", "docs/updates/PYTHON_TEST_REPORT_V0596.md",
    "docs/updates/MODIFIED_FILES_V0597.md", "docs/updates/PYTHON_TEST_REPORT_V0597.md",
    "docs/updates/MODIFIED_FILES_V0598.md", "docs/updates/PYTHON_TEST_REPORT_V0598.md",
    # 0.5.99 selected-residue VMD/quantitative analysis implementation and evidence.
    "analysis/residue_selection.py",
    "analysis/vmd_residue_focus.py",
    "analysis/residue_dynamics.py",
    "analysis/residue_dynamics_plotting.py",
    "app/gui/residue_focus.py",
    "tests/test_residue_selection_v0599.py",
    "tests/test_vmd_residue_focus_v0599.py",
    "tests/test_residue_dynamics_v0599.py",
    "tests/test_residue_focus_gui_v0599.py",
    "tests/test_residue_focus_integration_v0599.py",
    "tests/test_release_v0599.py",
    "docs/superpowers/specs/2026-08-24-selected-residue-vmd-analysis-design.md",
    "docs/superpowers/plans/2026-08-24-selected-residue-vmd-analysis.md",
    "docs/updates/MODIFIED_FILES_V0599.md", "docs/updates/PYTHON_TEST_REPORT_V0599.md",
    # 0.6.00 opt-in selected-residue interaction analysis and evidence.
    "analysis/residue_interactions.py",
    "analysis/residue_interaction_plotting.py",
    "tests/test_residue_interactions_v0600.py",
    "tests/test_residue_interactions_gui_v0600.py",
    "tests/test_residue_interactions_integration_v0600.py",
    "tests/test_release_v0600.py",
    "docs/superpowers/specs/2026-08-25-selected-residue-interaction-analysis-design.md",
    "docs/superpowers/plans/2026-08-25-selected-residue-interaction-analysis.md",
    "docs/updates/MODIFIED_FILES_V0600.md", "docs/updates/PYTHON_TEST_REPORT_V0600.md",
    # 0.6.01 selected-dataset batch analysis and release evidence.
    "docs/updates/MODIFIED_FILES_V0601.md",
    # 0.6.02 unified multimer MD/analysis/VMD workflow and release evidence.
    "docs/updates/MODIFIED_FILES_V0602.md", "docs/updates/PYTHON_TEST_REPORT_V0602.md",
    # 0.6.03 analysis dataset row-click selection and validation evidence.
    "docs/updates/MODIFIED_FILES_V0603.md", "docs/updates/PYTHON_TEST_REPORT_V0603.md",
    # 0.6.04 batch-analysis thread-affinity stability and validation evidence.
    "docs/updates/MODIFIED_FILES_V0604.md", "docs/updates/PYTHON_TEST_REPORT_V0604.md",
    # 0.6.05 big-thesis combination-report integration and validation evidence.
    "docs/updates/MODIFIED_FILES_V0605.md", "docs/updates/PYTHON_TEST_REPORT_V0605.md",
    # 0.6.06 conservative structure repair and unified project output evidence.
    "docs/updates/MODIFIED_FILES_V0606.md", "docs/updates/PYTHON_TEST_REPORT_V0606.md",
    # 0.6.07 undefined-name hotfix and verified release evidence.
    "docs/updates/MODIFIED_FILES_V0607.md", "docs/updates/PYTHON_TEST_REPORT_V0607.md",
    # 0.6.08 bounded cuFFT production fallback and verified release evidence.
    "docs/updates/MODIFIED_FILES_V0608.md", "docs/updates/PYTHON_TEST_REPORT_V0608.md",
    "docs/updates/MODIFIED_FILES_V0609.md", "docs/updates/PYTHON_TEST_REPORT_V0609.md",
    "docs/updates/MODIFIED_FILES_V0610.md", "docs/updates/PYTHON_TEST_REPORT_V0610.md",
    "docs/updates/MODIFIED_FILES_V0611.md", "docs/updates/PYTHON_TEST_REPORT_V0611.md",
    "docs/updates/MODIFIED_FILES_V0612.md",
    "docs/updates/PYTHON_TEST_REPORT_V0612.md",
    "tests/test_release_v0615.py",
    "tests/test_release_v0616.py",
    # 0.6.14 analysis trust/UI/Safe Stop fixes and release evidence.
    "docs/updates/MODIFIED_FILES_V0614.md",
    "docs/updates/PYTHON_TEST_REPORT_V0614.md",
    "app/console.py", "app/gui/console_page.py", "workflow/project_lock.py", "workflow/console_session.py",
    "docs/superpowers/specs/2026-09-06-autogmx-project-console-design.md",
    "docs/superpowers/plans/2026-09-06-autogmx-project-console.md",
    "tests/test_console_commands_v0610.py", "tests/test_console_project_lock_v0610.py",
    "tests/test_console_runner_stream_v0610.py", "tests/test_console_page_v0610.py",
    "docs/updates/PONYTAIL_AUDIT_V0563.md",
    # v0.6.18 Analysis scientific-correctness audit and closure evidence.
    "docs/updates/ANALYSIS_V7_PRE_REPAIR_AUDIT.md",
    "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V7_REPORT.md",
    "docs/updates/RELEASE_NOTES_v0.6.18.md",
    "docs/updates/ANALYSIS_V6_PRE_REPAIR_AUDIT.md",
    # v0.6.19 Analysis scientific-correctness V8 evidence.
    "docs/updates/ANALYSIS_V8_PRE_REPAIR_AUDIT.md",
    "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V8_REPORT.md",
    "docs/updates/RELEASE_NOTES_v0.6.19.md",
    # v0.6.20 Analysis scientific-correctness V9 evidence.
    "docs/updates/ANALYSIS_V9_PRE_REPAIR_AUDIT.md",
    "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V9_REPORT.md",
    "docs/updates/RELEASE_NOTES_v0.6.20.md",
    # v0.6.21 Analysis scientific-correctness V10 evidence.
    "docs/updates/ANALYSIS_V10_PRE_REPAIR_AUDIT.md",
    "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V10_REPORT.md",
    "docs/updates/RELEASE_NOTES_v0.6.21.md",
    # v0.6.22 Analysis scientific-correctness V11 evidence.
    "docs/updates/ANALYSIS_V11_PRE_REPAIR_AUDIT.md",
    "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V11_REPORT.md",
    "docs/updates/RELEASE_NOTES_v0.6.22.md",
    # v0.6.23 Analysis scientific-correctness V12 evidence and manual runtime gate.
    "docs/updates/ANALYSIS_V12_PRE_REPAIR_AUDIT.md",
    "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V12_REPORT.md",
    "REAL_GROMACS_VALIDATION_CHECKLIST.md",
    "docs/updates/RELEASE_NOTES_v0.6.23.md",
    # v0.6.24 GUI contract audit, release evidence and user validation checklist.
    "docs/updates/GUI_CONTRACT_V13_PRE_REPAIR_AUDIT.md",
    "docs/updates/GUI_CONTRACT_V13_REPORT.md",
    "docs/updates/GUI_RUNTIME_VALIDATION_CHECKLIST.md",
    "docs/updates/RELEASE_NOTES_v0.6.24.md",
    "docs/updates/v0.6.24.md",
    # v0.6.25 sampling correctness and verified intermediate reuse evidence.
    "docs/updates/ANALYSIS_REUSE_V14_PRE_REPAIR_AUDIT.md",
    "docs/updates/ANALYSIS_INTERMEDIATE_REUSE_V14_REPORT.md",
    "docs/updates/PERFORMANCE_REUSE_V14_REPORT.md",
    "docs/updates/REAL_GROMACS_PERFORMANCE_VALIDATION_CHECKLIST.md",
    "docs/updates/SASA_VALIDATION_V14_PRE_REPAIR_AUDIT.md",
    "docs/updates/SASA_VALIDATION_REUSE_V14_REPORT.md",
    "docs/updates/SASA_VALIDATION_PERFORMANCE_REPORT.md",
    "docs/updates/REAL_SASA_RUNTIME_VALIDATION_CHECKLIST.md",
    "docs/updates/2026-09-28-sasa-validation-v14-3-design.md",
    "docs/updates/2026-09-28-sasa-validation-v14-3-implementation-plan.md",
    "docs/updates/RELEASE_NOTES_v0.6.25.md",
    "docs/updates/v0.6.25.md",
    # v0.6.26 analysis closure, source-level validation and recovery evidence.
    "docs/updates/2026-09-29-v0.6.26-analysis-closure-design.md",
    "docs/updates/2026-09-29-v0.6.26-analysis-closure-plan.md",
    "docs/updates/ANALYSIS_CLOSURE_V15_REPORT.md",
    "docs/updates/RELEASE_NOTES_v0.6.26.md",
    "docs/updates/v0.6.26.md",
    # v0.6.27 combined wheel safety, persistent resume, provenance and V17.
    "docs/updates/GUI_WHEEL_SAFETY_V15_PRE_REPAIR_AUDIT.md",
    "docs/updates/GUI_WHEEL_SAFETY_V15_REPORT.md",
    "docs/updates/ANALYSIS_RESUME_V16_PRE_REPAIR_AUDIT.md",
    "docs/updates/COMPARISON_PROVENANCE_V16_PRE_REPAIR_AUDIT.md",
    "docs/updates/COMPARISON_PROVENANCE_V16_REPORT.md",
    "docs/updates/COMPARISON_PROVENANCE_V16_FOLLOWUP_FINDINGS.md",
    "docs/updates/TRAJECTORY_CAPABILITY_V17_PRE_REPAIR_AUDIT.md",
    "docs/updates/TRAJECTORY_CAPABILITY_V17_REPORT.md",
    "docs/updates/SINGLE_FRAME_PLOTTING_V17_REPORT.md",
    "docs/updates/RELEASE_NOTES_v0.6.27.md",
    "docs/updates/v0.6.27.md",
    "tests/test_trajectory_capability_v17.py",
    "tests/test_analysis_v15_closure.py",
    "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V6_REPORT.md",
    "CONTINUE_MODIFICATION_PROMPT_V0533.md", "pyproject.toml", "README.md", "requirements-build.txt",
    "requirements.txt", "version.py", "run-autogmx.ps1", "run-autogmx.sh", "visual_installer.py",
    "visual-install.ps1", "visual-install.sh", "Start-AutoGMX-Installer.bat", "USER_GUIDE.md",
    "MD_WORKFLOW_GUIDE.md", "docs/updates/PYTHON_BOOTSTRAP_FIX.md", "PYTHON_COMPATIBILITY.md",
    "docs/updates/PYTHON_MIGRATION_REPORT.md", "PYTHON_DEPENDENCY_MATRIX.md", "docs/updates/PYTHON_TEST_REPORT.md",
    "WSL_COMPATIBILITY.md", "GROMACS_INSTALL_PATH.md", "docs/updates/GROMACS_OFFICIAL_AUDIT.md",
    # 无 EXE 的一步式安装并启动入口。
    "AutoGMX.bat", "Start-AutoGMX.ps1", "Install-AutoGMX-All.bat", "AutoGMX.sh",
    # 一键在 WSL 里装配体环境（Miniforge + AmberTools/ACPYPE/Open Babel）。
    "Setup-Ligand-Env.bat",
)
WINDOWS_FILES = (
    # Keep the same six-entry layout as the user-supplied 0.5.2 Windows ZIP.
    # MODIFICATION_NOTES remains available in the source archive/payload.
    "INSTALLATION.md", "README.md", "USER_GUIDE.md",
)
LOCAL_ONLY_DESIGN_DRAFTS = {
    "docs/superpowers/plans/2026-09-29-v0627-gui-wheel-safe-controls.md",
    "docs/superpowers/plans/2026-09-29-v0627-persistent-analysis-resume.md",
    "docs/superpowers/plans/2026-09-30-comparison-provenance-p0.md",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def checksum_file(path: Path) -> Path:
    output = path.with_suffix(path.suffix + ".sha256")
    output.write_text(f"{sha256(path)}  {path.name}\n", encoding="ascii")
    return output


def version() -> str:
    """Return the active release identity from the shared authority."""
    return authoritative_version(ROOT)


def _preflight(requested_version: str | None = None, root: Path | None = None) -> str:
    """Validate release metadata before touching any output artifact."""
    root = ROOT if root is None else Path(root)
    active = prepare_release_version(root)
    if requested_version is not None and requested_version != active:
        raise VersionSyncError(
            f"Requested release version {requested_version} differs from authoritative version {active}"
        )
    return active


def source_paths() -> list[Path]:
    paths = [ROOT / name for name in SOURCE_FILES]
    for directory_name in SOURCE_DIRS:
        directory = ROOT / directory_name
        paths.extend(path for path in directory.rglob("*") if path.is_file())
    ignored_parts = {"__pycache__", ".pytest_cache", ".test-venv", "build", "dist", "x"}
    # The source tree is also used as a long-lived scratch area by the
    # analysis/release test runs.  Keep generated staging, task reports and
    # temporary pytest workspaces out of the distributable archive even when
    # they live below an otherwise legitimate source directory such as docs/.
    transient_prefixes = (
        "release-v", "task", "tmp", "fresh-extract-", "linux-v",
        ".pytest", ".task", ".tmp", ".review", ".t9",
    )
    return sorted({
        path for path in paths
        if path.is_file()
        # Installation probes and progress records are generated local state,
        # not distributable runtime source.
        and not path.is_relative_to(ROOT / "runtime" / "install")
        and not ignored_parts.intersection(path.relative_to(ROOT).parts)
        and path.relative_to(ROOT).as_posix() not in LOCAL_ONLY_DESIGN_DRAFTS
        and (
            path == ROOT / "workflow" / "task_readiness.py"
            or not any(part.lower().startswith(transient_prefixes)
                       for part in path.relative_to(ROOT).parts)
        )
        # Skip compiled bytecode, generated specs, and molecular-dynamics
        # input/trajectory data from the source release.  Runtime structures
        # and trajectories belong to a user's project, not to the distributable
        # source archive; keep only the hand-written packaging/autogmx.spec.
        and (
            path.suffix.lower() not in {
                ".exe", ".pyc", ".pyo", ".spec", ".pdb", ".ent", ".cif", ".xtc", ".trr", ".edr",
                ".tpr", ".cpt", ".log",
            }
            or path.name == "autogmx.spec"
            # The small, reviewed structures in examples are application/test
            # fixtures.  Excluding them makes the source archive incomplete.
            or path.is_relative_to(ROOT / "examples")
        )
        and not path.name.endswith((".tmp", ".bak"))
    })


def write_zip(
    path: Path,
    entries: list[tuple[Path, str]],
    extra: dict[str, bytes] | None = None,
    *,
    sanitize_local_checkout_metadata: bool = False,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    if temporary.exists():
        temporary.unlink()
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for source, target in entries:
            payload = (
                sanitized_archive_payload(source)
                if sanitize_local_checkout_metadata else None
            )
            if payload is None:
                archive.write(source, target)
            else:
                info = zipfile.ZipInfo.from_file(source, target)
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, payload, compresslevel=9)
        for target, payload in (extra or {}).items():
            archive.writestr(target, payload)
    os.replace(temporary, path)


def build_windows_archive(
    release_version: str,
    output_dir: Path = DIST,
    artifact_dir: Path = DIST,
    *,
    source_root: Path | None = None,
) -> Path:
    root = (ROOT if source_root is None else Path(source_root)).resolve()
    _preflight(release_version, root)
    output_dir = Path(output_dir)
    artifact_dir = Path(artifact_dir)
    executable = artifact_dir / f"AutoGMX-Setup-v{release_version}.exe"
    executable_checksum = executable.with_suffix(".exe.sha256")
    report = artifact_dir / "windows-build-report.json"
    required = [executable, executable_checksum, report, *(root / name for name in WINDOWS_FILES)]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError("Missing Windows release input(s): " + ", ".join(missing))
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / f"AutoGMX-Windows-v{release_version}.zip"
    write_zip(output, [(path, path.name) for path in required])
    checksum_file(output)
    return output


def build_source_archive(release_version: str) -> Path:
    _preflight(release_version)
    prefix = f"AutoGMX-Source-v{release_version}"
    files = source_paths()
    archived_payloads = {
        path: sanitized_archive_payload(path) or path.read_bytes()
        for path in files
    }
    manifest = {
        "schema_version": 1,
        "product": "AutoGMX reviewed source",
        "version": release_version,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "files": [
            {
                "path": path.relative_to(ROOT).as_posix(),
                "size": len(archived_payloads[path]),
                "sha256": hashlib.sha256(archived_payloads[path]).hexdigest(),
            }
            for path in files
        ],
    }
    output = DIST / f"{prefix}.zip"
    entries = [(path, f"{prefix}/{path.relative_to(ROOT).as_posix()}") for path in files]
    extra = {
        f"{prefix}/source-manifest.json": json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
    }
    write_zip(
        output, entries, extra,
        sanitize_local_checkout_metadata=True,
    )
    checksum_file(output)
    verify_source_archive(output, release_version)
    return output


def verify_source_archive(path: Path, release_version: str) -> dict[str, object]:
    """Re-open a source ZIP and verify its layout, manifest, sizes, and hashes."""
    prefix = f"AutoGMX-Source-v{release_version}"
    manifest_name = f"{prefix}/source-manifest.json"
    with zipfile.ZipFile(path, "r") as archive:
        infos = archive.infolist()
        names = [item.filename for item in infos]
        if len(names) != len(set(names)):
            raise RuntimeError(f"Source archive contains duplicate entries: {path}")
        if any(item.is_dir() or item.filename.endswith("/") for item in infos):
            raise RuntimeError(f"Source archive contains explicit directory entries: {path}")
        if any(
            not name.startswith(prefix + "/")
            or name.removeprefix(prefix + "/").startswith("/")
            for name in names
        ):
            raise RuntimeError(f"Source archive has an unexpected top-level layout: {path}")
        if any(item.compress_type != zipfile.ZIP_DEFLATED for item in infos):
            raise RuntimeError(f"Source archive contains a non-deflated entry: {path}")
        if manifest_name not in names:
            raise RuntimeError(f"Source archive is missing {manifest_name}")
        manifest = json.loads(archive.read(manifest_name).decode("utf-8"))
        if (
            manifest.get("schema_version") != 1
            or manifest.get("version") != release_version
        ):
            raise RuntimeError("Source archive manifest version/schema mismatch")
        rows = manifest.get("files")
        if not isinstance(rows, list):
            raise RuntimeError("Source archive manifest files must be a list")
        by_path: dict[str, dict[str, object]] = {}
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("path"), str):
                raise RuntimeError("Source archive manifest contains an invalid file row")
            relative = str(row["path"])
            if relative in by_path:
                raise RuntimeError(f"Duplicate manifest path: {relative}")
            by_path[relative] = row
        archived_relative = {
            name.removeprefix(prefix + "/")
            for name in names
            if name != manifest_name
        }
        if set(by_path) != archived_relative:
            missing = sorted(archived_relative - set(by_path))
            extra = sorted(set(by_path) - archived_relative)
            raise RuntimeError(
                f"Source manifest/archive entries differ; missing={missing}, extra={extra}"
            )
        for relative, row in by_path.items():
            payload = archive.read(f"{prefix}/{relative}")
            if int(row.get("size", -1)) != len(payload):
                raise RuntimeError(f"Source archive size mismatch: {relative}")
            expected = str(row.get("sha256") or "").lower()
            actual = hashlib.sha256(payload).hexdigest()
            if expected != actual:
                raise RuntimeError(f"Source archive SHA256 mismatch: {relative}")
    return {
        "path": str(path),
        "version": release_version,
        "files": len(by_path),
        "sha256": sha256(path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-only", action="store_true",
        help="Build and verify the source archive without requiring a Windows EXE.",
    )
    parser.add_argument(
        "--optimized-alias", action="store_true",
        help="Also create an optimized-auto-all-environments alias for handoff.",
    )
    parser.add_argument(
        "--output-dir", type=Path,
        help="Directory for generated source archive(s); defaults to the checkout dist/.",
    )
    parser.add_argument(
        "--release-version",
        help="Synchronize release metadata to X.Y.Z before building.",
    )
    args = parser.parse_args(argv)
    global DIST
    if args.output_dir is not None:
        DIST = args.output_dir.resolve()
    # Explicit CLI requests are the only release-builder path allowed to
    # synchronize metadata; a no-argument build remains read-only.
    release_version = prepare_release_version(ROOT, args.release_version)
    source = build_source_archive(release_version)
    result: dict[str, object] = {
        "version": release_version,
        "source": {"path": str(source), "size": source.stat().st_size, "sha256": sha256(source)},
    }
    if args.optimized_alias:
        optimized = DIST / f"AutoGMX-Source-v{release_version}-optimized-auto-all-environments.zip"
        shutil.copy2(source, optimized)
        checksum_file(optimized)
        result["optimized_source"] = {
            "path": str(optimized), "size": optimized.stat().st_size, "sha256": sha256(optimized),
        }
    if not args.source_only:
        windows = build_windows_archive(release_version)
        result["windows"] = {
            "path": str(windows), "size": windows.stat().st_size, "sha256": sha256(windows),
        }
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
