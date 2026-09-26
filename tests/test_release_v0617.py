from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_v0617_release_boundary_is_explicit() -> None:
    notes = (ROOT / "docs/releases/v0.6.17.md").read_text(encoding="utf-8")
    assert "AUTOGMX_V0617_P0_SOURCE_REPAIR_PASS" in notes
    assert "REAL_WINDOWS_GROMACS_VERIFICATION = NOT RUN" in notes
