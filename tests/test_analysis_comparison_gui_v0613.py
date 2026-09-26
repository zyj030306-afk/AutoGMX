import pytest
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QSignalSpy
from analysis.input_datasets import AnalysisDataset, DatasetStatus
from analysis.standalone import AnalysisInputs
from app.gui.analysis_comparison_panel import AnalysisComparisonPanel
from pathlib import Path

app = QApplication.instance() or QApplication([])

def ds(i, ready=True):
    return AnalysisDataset(i, i.upper(), Path('.'), Path('.'), '.', i, AnalysisInputs(), DatasetStatus.READY if ready else DatasetStatus.INCOMPLETE, (), i)

def test_initial_disabled():
    p=AnalysisComparisonPanel(); assert not p.comparison_enabled(); assert p.reference_dataset_id()==''; assert p.checked_comparator_ids()==()

def test_selection_and_reference_exclusion():
    p=AnalysisComparisonPanel(); p.set_datasets([ds('a'),ds('b'),ds('c')]); p.set_checked_dataset_ids(['a','b','c'])
    assert p.reference_dataset_id()=='a'; assert p.checked_comparator_ids()==('b','c'); assert p.comparison_enabled()

def test_reference_switch_and_manual_uncheck():
    p=AnalysisComparisonPanel(); p.set_datasets([ds('a'),ds('b'),ds('c')]); p.set_checked_dataset_ids(['a','b','c']); p.set_reference_dataset_id('b'); assert p.checked_comparator_ids()==('a','c')
    # uncheck c in comparator list
    item=p.comparator_list.item(1); item.setCheckState(item.checkState().Unchecked)
    p.set_checked_dataset_ids(['a','b','c']); assert 'c' not in p.checked_comparator_ids()

def test_unready_removes_and_deterministic_reference():
    p=AnalysisComparisonPanel(); p.set_datasets([ds('a'),ds('b'),ds('c')]); p.set_checked_dataset_ids(['a','b']); assert p.reference_dataset_id()=='a'
    p.set_datasets([ds('a',False),ds('b'),ds('c')]); assert p.reference_dataset_id()=='b'; assert p.checked_comparator_ids()==()

def test_metrics_exclude_pca_fel():
    p=AnalysisComparisonPanel(); assert p.selected_metrics(); assert all(x.casefold() not in {'pca','fel'} for x in p.selected_metrics())

def test_current_row_or_checked_id_order_does_not_change_reference():
    p = AnalysisComparisonPanel()
    p.set_datasets([ds('a'), ds('b'), ds('c')])
    p.set_checked_dataset_ids(['a', 'b', 'c'])
    p.set_reference_dataset_id('b')
    # A row-focus change is external state; changing checked-ID presentation
    # order must not silently reset the explicit reference.
    p.set_checked_dataset_ids(['c', 'b', 'a'])
    assert p.reference_dataset_id() == 'b'

def test_manual_uncheck_clears_only_after_leave_and_rejoin():
    p = AnalysisComparisonPanel()
    p.set_datasets([ds('a'), ds('b'), ds('c')])
    p.set_checked_dataset_ids(['a', 'b', 'c'])
    c_item = next(
        p.comparator_list.item(i)
        for i in range(p.comparator_list.count())
        if p.comparator_list.item(i).data(Qt.ItemDataRole.UserRole) == 'c'
    )
    c_item.setCheckState(c_item.checkState().Unchecked)
    assert p.checked_comparator_ids() == ('b',)
    p.set_checked_dataset_ids(['a', 'b'])
    p.set_checked_dataset_ids(['a', 'b', 'c'])
    assert 'c' in p.checked_comparator_ids()

def test_signals_are_single_and_stable_on_refresh():
    p = AnalysisComparisonPanel()
    ref_spy, cmp_spy, enabled_spy = QSignalSpy(p.referenceDatasetChanged), QSignalSpy(p.checkedComparatorIdsChanged), QSignalSpy(p.comparisonEnabledChanged)
    p.set_datasets([ds('a'), ds('b')])
    p.set_checked_dataset_ids(['a', 'b'])
    assert ref_spy.count() == 1 and ref_spy.at(0)[0] == 'a'
    assert cmp_spy.count() == 1 and tuple(cmp_spy.at(0)[0]) == ('b',)
    assert enabled_spy.count() == 1 and enabled_spy.at(0)[0] is True
    p.set_checked_dataset_ids(['a', 'b'])
    assert ref_spy.count() == cmp_spy.count() == enabled_spy.count() == 1

def test_unchecking_all_metrics_disables_comparison_and_emits_tuple():
    p = AnalysisComparisonPanel()
    p.set_datasets([ds('a'), ds('b')]); p.set_checked_dataset_ids(['a', 'b'])
    spy = QSignalSpy(p.metricsChanged)
    for row in range(p.metrics_list.count()):
        p.metrics_list.item(row).setCheckState(p.metrics_list.item(row).checkState().Unchecked)
    assert p.selected_metrics() == ()
    assert not p.comparison_enabled()
    assert spy.count() == p.metrics_list.count()
    assert all(isinstance(spy.at(i)[0], tuple) for i in range(spy.count()))

def test_qt_free_import_does_not_break_module():
    import subprocess, sys
    code = "import sys; sys.modules['PySide6'] = None; import app.gui.analysis_comparison_panel as m; assert hasattr(m, 'AnalysisComparisonPanel')"
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
