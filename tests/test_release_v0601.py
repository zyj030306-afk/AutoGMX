"""Release-identity smoke coverage for AutoGMX 0.6.01."""

from __future__ import annotations

import importlib
import re
import sys
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def test_v0601_features_remain_packaged_after_release() -> None:
    version = importlib.import_module("version")
    app = importlib.import_module("app")
    workflow = importlib.import_module("workflow")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    current = version.__version__
    assert app.__version__ == current
    assert workflow.__version__ == current
    assert project["project"]["version"] == current

    app_source = (ROOT / "app" / "__init__.py").read_text(encoding="utf-8")
    # Import-failure fallbacks are deliberately non-release identities;
    # the authoritative version is provided by the normal import path.
    assert re.findall(
        r'^\s+__version__\s*=\s*"([^"]+)"\s*$',
        app_source,
        flags=re.MULTILINE,
    ) == ["0+unknown"]

    workflow_source = (ROOT / "workflow" / "__init__.py").read_text(
        encoding="utf-8"
    )
    assert re.findall(
        r'^\s+__version__\s*=\s*"([^"]+)"\s*$',
        workflow_source,
        flags=re.MULTILINE,
    ) == ["0+unknown"]
    installer_iss = (ROOT / "packaging" / "installer.iss").read_text(
        encoding="utf-8"
    )
    installer_nsi = (ROOT / "packaging" / "installer.nsi").read_text(
        encoding="utf-8"
    )
    assert re.findall(
        r'^#define AppVersion "([^"]+)"$', installer_iss, flags=re.MULTILINE
    ) == [current]
    assert re.findall(
        r'^!define APP_VERSION "([^"]+)"$', installer_nsi, flags=re.MULTILINE
    ) == [current]

    main_window = (ROOT / "app" / "gui" / "main_window.py").read_text(
        encoding="utf-8"
    )
    plotting = (ROOT / "analysis" / "big_thesis_plotting.py").read_text(
        encoding="utf-8"
    )
    assert all(
        name in main_window
        for name in (
            "selected_residue_rmsd",
            "selected_residue_rmsf",
            "selected_residue_com",
            "selected_residue_dihedrals",
        )
    )
    assert '"big_thesis_plots": "大论文图"' in main_window
    assert "class BigThesisPlotRequest" in plotting
    assert "100_000" in plotting

    required = {
        "analysis/input_datasets.py",
        "analysis/batch_analysis.py",
        "app/gui/analysis_dataset_panel.py",
        "tests/test_analysis_input_datasets_v0601.py",
        "tests/test_analysis_dataset_panel_v0601.py",
        "tests/test_analysis_batch_v0601.py",
        "tests/test_residue_focus_draft_v0601.py",
    }
    archive_paths = {
        path.relative_to(ROOT).as_posix()
        for path in ROOT.rglob("*")
        if path.is_file()
    }
    assert required.issubset(archive_paths)
