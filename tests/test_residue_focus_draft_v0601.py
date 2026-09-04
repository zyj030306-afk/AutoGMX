"""Per-dataset residue focus draft contracts for AutoGMX 0.6.01."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import os

import pytest


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from analysis.residue_selection import ResidueCatalog, ResidueCatalogEntry
from app.gui.residue_focus import ResidueFocusPanel


def _entry(
    index: int,
    chain: str,
    resid: int,
    *,
    atom_offset: int = 0,
) -> ResidueCatalogEntry:
    atoms = (atom_offset + index * 3, atom_offset + index * 3 + 1, atom_offset + index * 3 + 2)
    return ResidueCatalogEntry(
        key=f"residue:{index}",
        chain_label=chain,
        segid=chain,
        chain_id=chain,
        resid=resid,
        insertion_code="",
        resname="ALA",
        residue_index=index,
        atom_indices=atoms,
        heavy_atom_indices=atoms[:2],
        atom_names=("N", "CA", "H"),
        atom_masses=(14.0, 12.0, 1.0),
        dihedrals=(),
    )


def _catalog(*entries: ResidueCatalogEntry) -> ResidueCatalog:
    atom_count = max(
        (atom for entry in entries for atom in entry.atom_indices),
        default=-1,
    ) + 1
    return ResidueCatalog(tuple(entries), atom_count, "segid", None)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def panel(app):
    widget = ResidueFocusPanel()
    yield widget
    widget.deleteLater()
    app.processEvents()


@pytest.fixture
def catalog() -> ResidueCatalog:
    return _catalog(
        _entry(0, "A", 1),
        _entry(1, "A", 2),
        _entry(2, "A", 3),
    )


def test_residue_focus_draft_round_trips_all_editable_state(
    panel: ResidueFocusPanel,
    app,
    catalog: ResidueCatalog,
) -> None:
    panel.set_catalog(catalog)
    panel.set_checked_keys(("residue:1", "residue:0"))
    panel.manual_input.setText(" A:3 ")
    panel.reference_mode.setCurrentIndex(panel.reference_mode.findData("time_ns"))
    panel.reference_frame.setValue(17)
    panel.reference_time.setValue(2.5)
    panel.interaction_checkbox.setChecked(True)
    app.processEvents()

    draft = panel.export_draft()
    panel.clear_catalog()
    panel.set_catalog(catalog)
    missing = panel.restore_draft(draft)

    assert missing == ()
    assert panel.export_draft() == draft
    assert draft.table_checked_keys == ("residue:0", "residue:1")
    assert draft.manual_expression == " A:3 "
    with pytest.raises(FrozenInstanceError):
        draft.reference_frame = 9  # type: ignore[misc]


def test_restore_drops_keys_missing_from_new_catalog(
    panel: ResidueFocusPanel,
) -> None:
    panel.set_catalog(_catalog(_entry(0, "A", 1), _entry(1, "A", 2)))
    panel.set_checked_keys(("residue:1",))
    draft = panel.export_draft()

    panel.set_catalog(_catalog(_entry(5, "B", 10, atom_offset=100)))
    missing = panel.restore_draft(draft)

    assert missing == ("residue:1",)
    assert panel.checked_keys() == ()


def test_restore_reparses_manual_expression_against_current_catalog(
    panel: ResidueFocusPanel,
) -> None:
    old_entry = _entry(0, "A", 3, atom_offset=0)
    new_entry = _entry(7, "A", 3, atom_offset=500)
    panel.set_catalog(_catalog(old_entry))
    panel.manual_input.setText("A:3")
    draft = panel.export_draft()

    panel.set_catalog(_catalog(new_entry))
    panel.restore_draft(draft)
    snapshot = panel.snapshot()

    assert tuple(entry.key for entry in snapshot.entries) == ("residue:7",)
    assert snapshot.entries[0].atom_indices == new_entry.atom_indices
    assert snapshot.entries[0].atom_indices != old_entry.atom_indices


def test_restore_requires_a_loaded_catalog(panel: ResidueFocusPanel) -> None:
    from app.gui.residue_focus import ResidueFocusDraft

    with pytest.raises(RuntimeError, match="catalog"):
        panel.restore_draft(ResidueFocusDraft())
