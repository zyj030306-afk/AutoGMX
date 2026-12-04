"""Regression for checked dataset activation and non-scientific ligand labels."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest, QSignalSpy
from PySide6.QtWidgets import QStyle, QStyleOptionViewItem

from app.gui.analysis_dataset_panel import AnalysisDatasetPanel
from analysis.standalone import AnalysisInputs
from analysis.vmd_integration import VmdInstallation
from test_analysis_dataset_panel_v0601 import discovery, panel, _click_cell
from test_selected_residue_analysis_gui_v0601 import (
    _two_dataset_discovery, _cache_catalog, assert_residue_controls_enabled,
)
from selected_residue_v0601_helpers import make_analysis_page, make_catalog


def test_check_without_focus_activates_latest_and_preserves_checks(panel, discovery):
    panel.set_discovery(discovery)
    for key in ('ready-1', 'ready-2'):
        panel.item_for_dataset(key).setCheckState(0, Qt.Checked)
        assert panel.current_dataset_id() == key
    assert panel.checked_dataset_ids() == ('ready-1', 'ready-2')
    panel.item_for_dataset('ready-2').setCheckState(0, Qt.Unchecked)
    assert panel.current_dataset_id() == 'ready-2'
    assert panel.checked_dataset_ids() == ('ready-1',)
    panel.set_discovery(discovery)
    assert panel.checked_dataset_ids() == ()
    assert panel.current_dataset_id() is None


def test_same_focused_row_check_notifies_loader(panel, discovery):
    panel.set_discovery(discovery)
    panel.set_current_dataset_id('ready-1')
    spy = QSignalSpy(panel.currentDatasetChanged)
    panel.item_for_dataset('ready-1').setCheckState(0, Qt.Checked)
    assert spy.count() == 1
    assert spy.at(0) == ['ready-1']


def test_keyboard_and_mouse_checks(panel, discovery, keep_qapplication_alive):
    panel.set_discovery(discovery)
    _click_cell(panel, 'ready-1', 0, keep_qapplication_alive)
    assert panel.current_dataset_id() == 'ready-1'
    assert panel.checked_dataset_ids() == ('ready-1',)
    panel.set_current_dataset_id('ready-2')
    panel.tree.setFocus()
    QTest.keyClick(panel.tree, Qt.Key_Space)
    keep_qapplication_alive.processEvents()
    assert panel.checked_dataset_ids() == ('ready-1', 'ready-2')


def test_page_check_enables_catalog_and_vmd(tmp_path, monkeypatch, keep_qapplication_alive):
    page = make_analysis_page(monkeypatch)
    monkeypatch.setattr(page, '_refresh_multimer_detection', lambda: None)
    discovery = _two_dataset_discovery(tmp_path)
    page._install_dataset_discovery(discovery)
    page._vmd_installation = VmdInstallation(Path(sys.executable), "fixture", "fixture", True)
    page._analysis_environment_payload = {"gromacs": {"commands": {"trjconv": True}}}
    monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
    for key in ('one', 'two'):
        _cache_catalog(page, key, make_catalog())
    try:
        page.dataset_panel.item_for_dataset('one').setCheckState(0, Qt.Checked)
        assert page._inputs is discovery.datasets[0].inputs
        assert_residue_controls_enabled(page, True)
        assert page.prepare_vmd_button.isEnabled()
        page.dataset_panel.item_for_dataset('two').setCheckState(0, Qt.Checked)
        assert page._inputs is discovery.datasets[1].inputs
        assert page.dataset_panel.checked_dataset_ids() == ('one', 'two')
        page._thread = object()
        page._update_vmd_buttons()
        assert not page.prepare_vmd_button.isEnabled()
        assert_residue_controls_enabled(page, False)
    finally:
        page._thread = None
        page.deleteLater()


def _project(tmp_path, replica=False):
    directory = tmp_path / '09_md'
    if replica:
        directory /= 'replica_001'
    directory.mkdir(parents=True)
    for name in ('md.tpr', 'md.xtc'):
        (directory / name).write_bytes(b'test')
    meta = tmp_path / '02_topology' / 'topology_components.json'
    meta.parent.mkdir()
    meta.write_text(json.dumps({'ligands': [
        {'component_id': 'ligand_F_1', 'component_label': 'NAP F:1', 'residue_name': 'L01'},
        {'component_id': 'ligand_G_1', 'component_label': 'NAP G:1', 'residue_name': 'L02'},
    ]}), encoding='utf-8')
    return AnalysisInputs(topology=directory/'md.tpr', trajectory=directory/'md.xtc',
                          ligand_resnames=['L01', 'L02']), meta


@pytest.mark.parametrize('replica', [False, True])
def test_labels_and_dropdown_keep_identifiers(tmp_path, monkeypatch, keep_qapplication_alive, replica):
    from app.gui.ligand_labels import ligand_display_labels
    inputs, _ = _project(tmp_path, replica)
    assert ligand_display_labels(inputs) == {'L01': 'NAP F:1', 'L02': 'NAP G:1'}
    page = make_analysis_page(monkeypatch)
    try:
        page._populate_analysis_primary_ligand(inputs, 'L02')
        assert page.analysis_primary_ligand.itemText(0) == 'NAP F:1（L01）'
        assert page.analysis_primary_ligand.currentText() == 'NAP G:1（L02）'
        assert page.analysis_primary_ligand.currentData() == 'L02'
        assert inputs.primary_ligand_resname == 'L02'
        page._populate_analysis_primary_ligand(AnalysisInputs(ligand_resnames=['L01']))
        assert page.analysis_primary_ligand.currentText() == '原名未知（L01）'
    finally:
        page.deleteLater()


@pytest.mark.parametrize('content', ['broken', '[]', '{"ligands": {}}', 'x' * (2*1024*1024+1),
    json.dumps({'ligands': [
        {'component_id':'a','residue_name':'L01','component_label':'A'},
        {'component_id':'b','residue_name':'L01','component_label':'B'}]})],
    ids=['malformed', 'wrong-root', 'wrong-list', 'oversized', 'conflict'])
def test_unreliable_metadata_is_unknown(tmp_path, content):
    from app.gui.ligand_labels import ligand_display_labels
    inputs, meta = _project(tmp_path)
    meta.write_text(content, encoding='utf-8')
    assert ligand_display_labels(inputs) == {}


def test_detached_and_cross_directory_inputs_do_not_borrow_labels(tmp_path):
    from app.gui.ligand_labels import ligand_display_labels
    inputs, meta = _project(tmp_path)
    inputs.trajectory = tmp_path / 'other' / 'md.xtc'
    assert ligand_display_labels(inputs) == {}
    inputs.topology = tmp_path / 'md.tpr'
    inputs.trajectory = tmp_path / 'md.xtc'
    assert ligand_display_labels(inputs) == {}


def test_metadata_missing_and_other_project_isolation(tmp_path):
    from app.gui.ligand_labels import ligand_display_labels
    first, _ = _project(tmp_path / 'first')
    second, metadata = _project(tmp_path / 'second')
    metadata.write_text(json.dumps({'ligands': [
        {'component_id': 'x', 'component_label': 'OTHER B:9', 'residue_name': 'L01'}
    ]}), encoding='utf-8')
    assert ligand_display_labels(first)['L01'] == 'NAP F:1'
    assert ligand_display_labels(second) == {'L01': 'OTHER B:9'}
    metadata.unlink()
    assert ligand_display_labels(second) == {}


def test_metadata_reparse_point_is_not_followed(tmp_path, monkeypatch):
    from pathlib import Path
    from app.gui.ligand_labels import ligand_display_labels
    inputs, metadata = _project(tmp_path)
    original = Path.lstat

    def lstat(path, *a, **k):
        if path == metadata:
            return SimpleNamespace(st_mode=0, st_file_attributes=0x400)
        return original(path, *a, **k)

    monkeypatch.setattr(Path, 'lstat', lstat)
    assert ligand_display_labels(inputs) == {}


def test_actual_checkbox_loads_once_and_keeps_draft(tmp_path, monkeypatch, keep_qapplication_alive):
    page = make_analysis_page(monkeypatch)
    monkeypatch.setattr(page, '_refresh_multimer_detection', lambda: None)
    discovery = _two_dataset_discovery(tmp_path)
    page._install_dataset_discovery(discovery)
    page._vmd_installation = VmdInstallation(Path(sys.executable), "fixture", "fixture", True)
    page._analysis_environment_payload = {"gromacs": {"commands": {"trjconv": True}}}
    monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
    requests = []

    def request_catalog(dataset_id, generation, topology):
        from app.gui.main_window import _topology_content_fingerprint
        requests.append(dataset_id)
        page._catalog_request_dataset_id = dataset_id
        page._on_residue_catalog_ready(dataset_id, generation,
            _topology_content_fingerprint(topology), make_catalog())

    monkeypatch.setattr(page, '_start_residue_catalog_worker', request_catalog)
    panel = page.dataset_panel
    page.resize(1100, 900)
    page.show()
    keep_qapplication_alive.processEvents()
    try:
        item = panel.item_for_dataset('one')
        option = QStyleOptionViewItem()
        panel.tree.itemDelegate().initStyleOption(option, panel.tree.indexFromItem(item, 0))
        option.rect = panel.tree.visualItemRect(item)
        rect = panel.tree.style().subElementRect(QStyle.SE_ItemViewItemCheckIndicator, option, panel.tree)
        QTest.mouseClick(panel.tree.viewport(), Qt.LeftButton, pos=rect.center())
        keep_qapplication_alive.processEvents()
        assert panel.checked_dataset_ids() == ('one',)
        assert requests == ['one']
        assert_residue_controls_enabled(page, True)
        assert page.prepare_vmd_button.isEnabled()
        assert page.residue_focus_panel.checked_keys() == ()
        assert page.dataset_panel.grab().save(str(tmp_path / 'checkbox-loaded.png'))
        panel.item_for_dataset('two').setCheckState(0, Qt.Checked)
        assert requests == ['one', 'two']
        item.setCheckState(0, Qt.Unchecked)
        item.setCheckState(0, Qt.Checked)
        assert requests == ['one', 'two']  # A cached catalog restores instead of reloading.
        assert page._current_dataset_id == 'one'
    finally:
        page.close()
        page.deleteLater()
