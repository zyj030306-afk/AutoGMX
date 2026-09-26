# Analysis selection and labels Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Checkbox activation loads the current dataset; original ligand labels remain separate from analysis identifiers.

**Architecture:** Reuse currentDatasetChanged and AnalysisPage loading. A small Qt-free display helper reads bounded metadata only from the canonical production project's topology directory; it never changes scientific inputs.

**Tech Stack:** Python stdlib, existing PySide6 and pytest.

## Global Constraints

No remote actions, no MD data changes, no GitHub publication or ZIP replacement. Preserve dirty changes. Default checks remain off, unchecking preserves the viewed draft. Missing/ambiguous metadata remains unknown. Inline execution per prior user choice; executing-plans skill is unavailable, so execute this checklist directly.

## Task 1: Selection and display

Files: app/gui/analysis_dataset_panel.py, app/gui/main_window.py; new app/gui/ligand_labels.py; new tests/test_analysis_selection_labels_v0610.py.

Interfaces: ligand_display_labels(inputs) -> dict[str, str]; currentDatasetChanged(str); preserve dropdown itemData as residue_name.

- [ ] Write regression for programmatic check without focus, actual mouse/keyboard checks, multi-selection, uncheck and rescan. Add AnalysisPage integration using cached residue catalog and validated VMD test object.
- [ ] Run new tests before implementation to establish failure.
- [ ] On checking a selectable item, setCurrentItem(item); if already current emit currentDatasetChanged explicitly. Existing page id guard prevents duplicate loads.

```python
if item.checkState(self.CHECK_COLUMN) is Qt.CheckState.Checked:
    if self.tree.currentItem() is item:
        self.currentDatasetChanged.emit(dataset_id)
    else:
        self.tree.setCurrentItem(item)
```

- [ ] Read only md.tpr with matching trajectory parent/stem in root/09_md[/replica_NNN]; read root/02_topology/topology_components.json, regular non-reparse paths only, at most 2 MiB. Validate ligands list and unique residue-to-component_label identity. Missing or conflicting entries do not supply a label.
- [ ] Format each dropdown option using the helper, preserving itemData and existing requested selection:

```python
label = labels.get(name, '原名未知')
self.analysis_primary_ligand.addItem(f'{label}（{name}）', name)
```

- [ ] Test missing, malformed, oversized, conflicting and unrelated-project metadata, replica paths, retained chain labels and unchanged identifiers.
- [ ] Run existing dataset panel, selected-residue GUI, multimer and batch regression tests. Review syntax/diff and actual offscreen Qt interactions. Record evidence and limits in docs/analysis-selection-labels-20260907.md.
- [ ] Deliver local modified files; avoid blanket commits of main_window.py because it contains unrelated user changes.

## Review

Plan covers the approved behavior without extending naming to reports or numerical selections. Canonical production layout intentionally rejects detached files: their original labels cannot be proved from directory order.
