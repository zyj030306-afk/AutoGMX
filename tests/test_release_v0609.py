"""Release identity and source packaging for transactional MD restarts."""

import re
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 support
    tomllib = None

import app
import workflow
import version
from test_release_v0608 import ROOT, archives


def test_v0609_identity_is_exact():
    assert version.__version__ == app.__version__ == workflow.__version__
    assert tuple(map(int, version.__version__.split('.'))) >= (0, 6, 9)
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    project_version = (
        tomllib.loads(text)["project"]["version"] if tomllib is not None
        else re.search(r'(?m)^version\s*=\s*"([^"]+)"\s*$', text).group(1)
    )
    assert project_version == version.__version__


def test_v0609_source_contains_implementation_tests_and_evidence():
    records = {"docs/updates/MODIFIED_FILES_V0609.md", "docs/updates/PYTHON_TEST_REPORT_V0609.md"}
    required = records | {
        "workflow/md_restart.py", "workflow/control.py", "workflow/runner.py",
        "app/gui/restart_support.py", "app/gui/main_window.py",
        "tests/test_md_restart_gui_v0609.py", "tests/test_md_restart_transaction_v0609.py",
        "tests/test_md_restart_planning_v0609.py", "tests/test_md_restart_preparation_v0609.py",
        "tests/test_md_restart_state_v0609.py", "tests/test_md_restart_integration_v0609.py",
        "docs/superpowers/specs/2026-09-04-transactional-md-restart-design.md",
        "docs/superpowers/plans/2026-09-04-transactional-md-restart.md",
    }
    assert records <= set(archives.SOURCE_FILES)
    assert required <= {path.relative_to(ROOT).as_posix() for path in archives.source_paths()}
