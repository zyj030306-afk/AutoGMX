# v0.6.16 source-package audit report

Audited source: `.autogmx-v0611-source-133104`.

The source-package-only bump is safe. Active source identity is synchronized
to `0.6.16` in `version.py`, `app/__init__.py`, `workflow/__init__.py`, and
`pyproject.toml`; installer template defaults and runtime compatibility
generation use the same value. Historical generated EXE/dist outputs were
left untouched and are excluded from source packaging.

`packaging/build_release_archives.py` derives archive naming from
`pyproject.toml` and verifies source manifest layout, sizes, and hashes. The
new `tests/test_release_v0616.py` covers that contract and the explicit
real-platform/GROMACS verification boundary. The focused command
`python -m pytest -q --basetemp=.pytest-v0616-run2 tests/test_release_v0615.py tests/test_release_v0616.py`
passed: 6 tests.

No real GROMACS or Windows process-control verification is claimed. No source
archive was generated; packaging remains deferred until requested.
