from pathlib import Path

from test_release_v0608 import archives

ROOT = Path(__file__).resolve().parents[1]


def test_v0610_console_entries_remain_packaged_under_newer_release():
    required = {
        'app/console.py', 'app/gui/console_page.py', 'workflow/project_lock.py',
        'workflow/console_session.py', 'tests/test_console_commands_v0610.py',
        'docs/superpowers/specs/2026-09-06-autogmx-project-console-design.md',
        'docs/superpowers/plans/2026-09-06-autogmx-project-console.md',
        'docs/updates/MODIFIED_FILES_V0610.md', 'docs/updates/PYTHON_TEST_REPORT_V0610.md',
    }
    assert required <= set(archives.SOURCE_FILES)
    assert all((ROOT / path).is_file() for path in required)


def test_source_archive_keeps_the_reviewed_component_example():
    packaged = {
        path.relative_to(ROOT).as_posix() for path in archives.source_paths()
    }
    assert 'examples/two_peptide_complex.pdb' in packaged
