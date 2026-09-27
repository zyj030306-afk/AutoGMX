from __future__ import annotations

import re
from pathlib import Path

import app
import version
import workflow
from test_release_v0608 import archives


ROOT = Path(__file__).resolve().parents[1]


def test_v0613_release_identity_and_server_assets() -> None:
    current = version.__version__
    assert version.__version__ == app.__version__ == workflow.__version__ == current
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(rf'(?m)^version\s*=\s*"{re.escape(current)}"$', pyproject)
    assert f'#define AppVersion "{current}"' in (ROOT / "packaging/installer.iss").read_text(encoding="utf-8")
    assert f'!define APP_VERSION "{current}"' in (ROOT / "packaging/installer.nsi").read_text(encoding="utf-8")
    for relative in (
        "server/install_server.sh", "server/doctor.sh", "server/slurm/autogmx.slurm",
        "packaging/build_server_release.py", "packaging/build_platform_releases.py",
        "Build-AutoGMX-Releases.bat", "docs/updates/MODIFIED_FILES_V0612.md", "docs/updates/v0.6.13.md",
    ):
        assert (ROOT / relative).is_file()
    packaged = {path.relative_to(ROOT).as_posix() for path in archives.source_paths()}
    assert {
        "server/install_server.sh", "server/doctor.sh", "server/slurm/autogmx.slurm",
        "packaging/build_server_release.py", "packaging/build_platform_releases.py",
        "Build-AutoGMX-Releases.bat", "tests/test_server_release_v0612.py",
        "tests/test_dual_platform_release_v0612.py",
    } <= packaged


def test_v0613_release_notes_define_comparison_scope_and_atomic_pair_contract() -> None:
    text = (ROOT / "docs/updates/v0.6.13.md").read_text(encoding="utf-8")
    for required in (
        "Comparative Analysis",
        "只读结果层",
        "不重新运行 GROMACS",
        "PCA",
        "FEL",
        "AutoGMX-Windows-v0.6.13.zip",
        "AutoGMX-Linux-v0.6.13.tar.gz",
        "任一平台失败则整次发布失败",
    ):
        assert required in text
