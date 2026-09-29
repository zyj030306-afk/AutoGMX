# GUI Wheel Safety V15 — Pre-repair Audit

Date: 2026-09-29
Scope: production Python under `app/gui` before the V15 safe-input migration.

## Measured baseline

The following fresh repository-root commands were run against the pre-repair
source:

```powershell
rg -n 'QComboBox\(|QSpinBox\(|QDoubleSpinBox\(|wheelEvent|eventFilter|installEventFilter|setFocusPolicy' app/gui
(rg -o 'QComboBox\(' app/gui -g '*.py' | Measure-Object -Line).Lines
(rg -o 'QSpinBox\(' app/gui -g '*.py' | Measure-Object -Line).Lines
(rg -o 'QDoubleSpinBox\(' app/gui -g '*.py' | Measure-Object -Line).Lines
```

| Raw Qt constructor | Measured calls | Expected baseline | Difference |
| --- | ---: | ---: | --- |
| `QComboBox(` | 62 | 62 | none |
| `QSpinBox(` | 27 | 27 | none |
| `QDoubleSpinBox(` | 23 | 23 | none |

The constructor search returned the 112 locations catalogued below.  It returned
no `wheelEvent`, `eventFilter`, `installEventFilter`, or `setFocusPolicy` match
in `app/gui`.  Thus this audit records **no source-visible per-control or
application-wide wheel handler/filter/focus-policy implementation** at this
baseline.  This is a statement about the searched source, not a claim about Qt
runtime propagation or platform behaviour.

No call site has source-visible evidence that changing its value with the mouse
wheel is an intentional interaction.  Widget names, ranges, signals, tooltips,
and ordinary use of native Qt base classes do not establish that intent.  In
particular, this audit does not infer behaviour for a closed combo, its popup,
or a parent scroll area from the absence of an override.

## Complete raw-constructor inventory

Legend: every table row is a raw constructor call.  The `existing wheel/event
handling` and `intentional wheel-edit evidence` fields shown in each section
apply to every listed row unless a row states otherwise.

### `app/gui/main_window.py` — `ProjectPage.__init__`

**Container context:** `ProjectPage` parameter forms.  The constructor creates
`parameter_content` and puts it in `parameter_scroll` (`QScrollArea`, lines
1647–1662) after assembling the forms; this establishes the page-level scroll
container.  The source does not attach a distinct wheel policy to any listed
control.  **Existing wheel/event handling:** none found by the repository-wide
search.  **Intentional wheel-edit evidence:** none found.

| Line | Base control | Attribute |
| ---: | --- | --- |
| 643 | `QComboBox` | `primary_ligand` |
| 648 | `QComboBox` | `system_type` |
| 659 | `QDoubleSpinBox` | `ph` |
| 678 | `QComboBox` | `buffer_name` |
| 681 | `QDoubleSpinBox` | `buffer_amount` |
| 703 | `QComboBox` | `salt_component` |
| 718 | `QDoubleSpinBox` | `salt_amount` |
| 725 | `QComboBox` | `solution_kind` |
| 729 | `QComboBox` | `solution_component` |
| 730 | `QDoubleSpinBox` | `solution_amount` |
| 732 | `QComboBox` | `solution_unit` |
| 735 | `QDoubleSpinBox` | `solution_molar_mass` |
| 739 | `QDoubleSpinBox` | `solution_density` |
| 743 | `QSpinBox` | `solution_molecular_charge` |
| 746 | `QComboBox` | `solution_counterion` |
| 749 | `QSpinBox` | `solution_counterion_charge` |
| 752 | `QComboBox` | `solvent_forcefield_family` |
| 772 | `QComboBox` | `solution_parameterization` |
| 794 | `QComboBox` | `forcefield` |
| 798 | `QComboBox` | `water` |
| 805 | `QComboBox` | `structural_water` |
| 821 | `QDoubleSpinBox` | `temperature` |
| 825 | `QDoubleSpinBox` | `pressure` |
| 830 | `QComboBox` | `box_type` |
| 836 | `QDoubleSpinBox` | `box_distance` |
| 894 | `QComboBox` | `timestep` |
| 904 | `QSpinBox` | `em_steps` |
| 908 | `QDoubleSpinBox` | `em_force_tolerance` |
| 912 | `QDoubleSpinBox` | `nvt_time` |
| 916 | `QDoubleSpinBox` | `npt_time` |
| 920 | `QDoubleSpinBox` | `trajectory_interval` |
| 924 | `QDoubleSpinBox` | `energy_interval` |
| 949 | `QSpinBox` | `random_seed` |
| 957 | `QComboBox` | `ligand_parameter_target` |
| 961 | `QComboBox` | `ligand_method` |
| 970 | `QSpinBox` | `ligand_charge` |
| 975 | `QComboBox` | `ligand_forcefield_family` |
| 1038 | `QSpinBox` | `smiles_charge` |
| 1075 | `QComboBox` | `qm_target` |
| 1076 | `QComboBox` | `qm_method` |
| 1079 | `QSpinBox` | `qm_unpaired` |
| 1082 | `QComboBox` | `qm_solvent` |
| 1087 | `QDoubleSpinBox` | `duration_value` |
| 1092 | `QComboBox` | `duration_unit` |
| 1097 | `QComboBox` | `duration_preset` |
| 1117 | `QSpinBox` | `replicas` |
| 1137 | `QComboBox` | `rmsd_reference_mode` |
| 1167 | `QComboBox` | `cpu_limit_mode` |
| 1170 | `QSpinBox` | `cpu_limit_value` |
| 1179 | `QComboBox` | `memory_limit_mode` |
| 1182 | `QDoubleSpinBox` | `memory_limit_value` |
| 1193 | `QSpinBox` | `gpu_target_percent` |
| 1202 | `QSpinBox` | `gpu_device` |
| 1215 | `QSpinBox` | `benchmark_steps` |
| 1224 | `QComboBox` | `benchmark_goal` |
| 1232 | `QSpinBox` | `max_parallel_replicas` |
| 1287 | `QComboBox` | `workflow_mode` |
| 1290 | `QComboBox` | `workflow_template` |

### `app/gui/main_window.py` — `AnalysisPage.__init__`

**Container context:** `AnalysisPage` analysis forms, later installed as the
widget of `AnalysisScrollArea` by `MainWindow.__init__` (lines 13816–13822).
The source proves that page-level scroll relationship, not an individual
per-widget event path.  **Existing wheel/event handling:** none found.
**Intentional wheel-edit evidence:** none found.

| Line | Base control | Attribute |
| ---: | --- | --- |
| 7998 | `QComboBox` | `analysis_primary_ligand` |
| 8019 | `QSpinBox` | `vmd_frame_step` |
| 8053 | `QComboBox` | `vmd_residue_mode` |
| 8199 | `QComboBox` | `big_thesis_unit` |
| 8213 | `QSpinBox` | `animation_max_frames` |
| 8221 | `QSpinBox` | `animation_fps` |
| 8240 | `QDoubleSpinBox` | `start_ns` |
| 8246 | `QDoubleSpinBox` | `end_ns` |
| 8252 | `QComboBox` | `report_language` |
| 8256 | `QComboBox` | `rmsd_reference_mode` |
| 8270 | `QComboBox` | `analysis_execution_profile` |
| 8288 | `QSpinBox` | `max_analysis_frames` |
| 8299 | `QSpinBox` | `analysis_cpu_threads` |

### `app/gui/heme_panel.py` — `HemeWorkflowPanel.__init__`

**Container context:** `HemeWorkflowPanel`, embedded by `ProjectPage` in its
advanced parameter form (`main_window.py:1457–1458`), which is in the
`parameter_scroll` context described above.  **Existing wheel/event handling:**
none found.  **Intentional wheel-edit evidence:** none found.

| Line | Base control | Attribute |
| ---: | --- | --- |
| 85 | `QComboBox` | `target` |
| 86 | `QComboBox` | `route` |
| 122 | `QComboBox` | `heme_type` |
| 127 | `QComboBox` | `oxidation` |
| 131 | `QComboBox` | `spin` |
| 136 | `QComboBox` | `coordination` |
| 141 | `QSpinBox` | `multiplicity` |
| 144 | `QDoubleSpinBox` | `confirmed_ph` |
| 161 | `QComboBox` | `mcpb_engine` |
| 168 | `QComboBox` | `qmmm_base_mode` |
| 186 | `QSpinBox` | `qmmm_charge` |
| 188 | `QSpinBox` | `qmmm_multiplicity` |
| 190 | `QComboBox` | `qmmm_method` |
| 196 | `QComboBox` | `mechanistic_class` |
| 199 | `QComboBox` | `electron_donor` |
| 202 | `QComboBox` | `oxidant_source` |
| 205 | `QComboBox` | `catalytic_state` |

### `app/gui/explicit_buffer_panel.py`

**Container context:** `_FormEditor.__init__` (a `QGroupBox`) contains the
first two rows; `ExplicitBufferPanel.__init__` owns the remaining form rows.
`ProjectPage` creates it at `main_window.py:697`; the audit establishes its
parent-panel relationship, but finds no local `QScrollArea` in this module.
**Existing wheel/event handling:** none found.  **Intentional wheel-edit
evidence:** none found.

| Line | Enclosing widget | Base control | Attribute |
| ---: | --- | --- | --- |
| 22 | `_FormEditor` | `QSpinBox` | `charge` |
| 25 | `_FormEditor` | `QDoubleSpinBox` | `fraction` |
| 108 | `ExplicitBufferPanel` | `QComboBox` | `parameterization` |
| 111 | `ExplicitBufferPanel` | `QComboBox` | `ratio_mode` |
| 114 | `ExplicitBufferPanel` | `QDoubleSpinBox` | `pka` |
| 118 | `ExplicitBufferPanel` | `QComboBox` | `counter_cation` |
| 121 | `ExplicitBufferPanel` | `QComboBox` | `counter_anion` |

### `app/gui/phosphate_buffer_panel.py` — `PhosphateBufferPanel.__init__`

**Container context:** `PhosphateBufferPanel`, created by `ProjectPage` at
`main_window.py:695`; no local `QScrollArea` is found in this module.
**Existing wheel/event handling:** none found.  **Intentional wheel-edit
evidence:** none found.

| Line | Base control | Attribute |
| ---: | --- | --- |
| 19 | `QComboBox` | `parameterization` |
| 22 | `QComboBox` | `ratio_mode` |
| 25 | `QDoubleSpinBox` | `manual_fraction` |

### `app/gui/residue_focus.py` — `ResidueFocusPanel.__init__`

**Container context:** `ResidueFocusPanel`, added to `AnalysisPage` at
`main_window.py:8152–8153`, therefore within the `AnalysisScrollArea` page
context.  No local `QScrollArea` is found in this module.  **Existing
wheel/event handling:** none found.  **Intentional wheel-edit evidence:** none
found.

| Line | Base control | Attribute |
| ---: | --- | --- |
| 139 | `QComboBox` | `reference_mode` |
| 144 | `QSpinBox` | `reference_frame` |
| 149 | `QDoubleSpinBox` | `reference_time` |

### `app/gui/linux_export_dialog.py` — `LinuxExportDialog.__init__`

**Container context:** standalone `LinuxExportDialog` (`QDialog`); no
`QScrollArea` is found in this module.  **Existing wheel/event handling:** none
found.  **Intentional wheel-edit evidence:** none found.

| Line | Base control | Attribute |
| ---: | --- | --- |
| 63 | `QComboBox` | `scheduler` |
| 81 | `QComboBox` | `gpu_style` |
| 87 | `QSpinBox` | `nodes` |
| 90 | `QSpinBox` | `mpi_ranks` |
| 93 | `QSpinBox` | `openmp_threads` |
| 96 | `QSpinBox` | `gpu_count` |

### `app/gui/install_wizard.py` — `ModePage.__init__`

**Container context:** `ModePage` (`QWizardPage`), subsequently added to
`InstallWizard` (`QWizard`); no `QScrollArea` is found in this module.
**Existing wheel/event handling:** none found.  **Intentional wheel-edit
evidence:** none found.

| Line | Base control | Attribute |
| ---: | --- | --- |
| 214 | `QComboBox` | `mode` |
| 236 | `QComboBox` | `gromacs_version` |
| 248 | `QComboBox` | `gromacs_acceleration` |

### `app/gui/analysis_comparison_panel.py` — `AnalysisComparisonPanel.__init__`

**Container context:** `AnalysisComparisonPanel` (`QWidget`) in the module's
Qt-enabled `else` branch; no `QScrollArea` is found in this module.  **Existing
wheel/event handling:** none found.  **Intentional wheel-edit evidence:** none
found.

| Line | Base control | Attribute |
| ---: | --- | --- |
| 76 | `QComboBox` | `reference_combo` |

### `app/gui/workflow_graph.py` — `WorkflowGraphEditor.__init__`

**Container context:** `WorkflowGraphEditor` (`QWidget`) node-library/inspector
editor; no `QScrollArea` is found in this module.  **Existing wheel/event
handling:** none found.  **Intentional wheel-edit evidence:** none found.

| Line | Base control | Attribute |
| ---: | --- | --- |
| 190 | `QComboBox` | `library_kind` |

## Pre-repair conclusion

All 112 production constructor calls are direct Qt base-class constructions.
The complete inventory spans the nine raw-constructor modules listed above.
The source contains two relevant page-level `QScrollArea` contexts in
`main_window.py`: `parameter_scroll` for the `ProjectPage` parameter content
and `AnalysisScrollArea` for `AnalysisPage`.  It does not contain source-visible
wheel overrides, filters, focus-policy changes, or deliberately documented
wheel-edit exceptions for the audited controls.  Runtime wheel dispatch,
including parent-scroll propagation and combo popup behaviour, requires the
focused Qt tests and manual Windows validation specified for the migration; it
cannot be proven by this inventory alone.
