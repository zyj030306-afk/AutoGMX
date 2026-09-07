from pathlib import Path
import tomllib

import app
import workflow
import version
from test_release_v0608 import archives

ROOT = Path(__file__).resolve().parents[1]


def test_release_identity_and_console_entries():
    assert version.__version__ == app.__version__ == workflow.__version__ == '0.6.10'
    assert tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version'] == '0.6.10'
    required = {
        'app/console.py', 'app/gui/console_page.py', 'workflow/project_lock.py',
        'workflow/console_session.py', 'tests/test_console_commands_v0610.py',
        'docs/superpowers/specs/2026-09-06-autogmx-project-console-design.md',
        'docs/superpowers/plans/2026-09-06-autogmx-project-console.md',
        'MODIFIED_FILES_V0610.md', 'PYTHON_TEST_REPORT_V0610.md',
    }
    assert required <= set(archives.SOURCE_FILES)
    assert all((ROOT / path).is_file() for path in required)
