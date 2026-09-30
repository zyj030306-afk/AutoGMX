from __future__ import annotations

import re
import tomllib
from pathlib import Path

import app
import version
import workflow

ROOT = Path(__file__).resolve().parents[1]


def _source_paths() -> set[str]:
    import sys
    sys.path.insert(0, str(ROOT / "packaging"))
    import build_release_archives as archives
    return {path.relative_to(ROOT).as_posix() for path in archives.source_paths()}


def test_v0614_identity_and_packaging_metadata_are_synchronized():
    current = version.__version__
    assert version.__version__ == app.__version__ == workflow.__version__ == current
    assert tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"] == current
    assert f'#define AppVersion "{current}"' in (ROOT / "packaging/installer.iss").read_text(encoding="utf-8")
    assert f'!define APP_VERSION "{current}"' in (ROOT / "packaging/installer.nsi").read_text(encoding="utf-8")


def test_v0614_trust_assets_and_release_notes_are_packaged():
    paths = _source_paths()
    required = {
        "analysis/result_model.py", "analysis/provenance.py", "analysis/artifact_manifest.py",
        "analysis/result_registry.py", "analysis/legacy_result_adapter.py", "analysis/report_consistency.py",
        "docs/schemas/analysis-results-v1.schema.json", "docs/schemas/run-provenance-v1.schema.json",
        "docs/schemas/run-provenance-v2.schema.json",
        "docs/schemas/artifact-manifest-v1.schema.json", "docs/schemas/report-consistency-v1.schema.json",
        "docs/updates/v0.6.14.md", "tests/test_analysis_comparison_color_gui_v0614.py",
        "tests/test_windows_safe_stop_v0614.py", "docs/updates/MODIFIED_FILES_V0614.md", "docs/updates/PYTHON_TEST_REPORT_V0614.md",
    }
    assert required <= paths
    text = (ROOT / "docs/updates/v0.6.14.md").read_text(encoding="utf-8")
    for phrase in (
        "RunProvenance", "ArtifactManifest", "AnalysisResult", "stale-rerun protection",
        "report consistency", "LEGACY_UNVERIFIED", "pairwise overlays", "#RRGGBB",
        "AutoGMX-Windows-v0.6.14.zip", "AutoGMX-Linux-v0.6.14.tar.gz",
    ):
        assert phrase in text


def test_paired_release_contract_names_exactly_one_archive_per_platform():
    import sys
    sys.path.insert(0, str(ROOT / "packaging"))
    from build_platform_releases import _release_from_output
    release = _release_from_output("0.6.14", ROOT / "dist" / "release-v0.6.14")
    assert release.windows_zip.name == "AutoGMX-Windows-v0.6.14.zip"
    assert release.linux_tarball.name == "AutoGMX-Linux-v0.6.14.tar.gz"
