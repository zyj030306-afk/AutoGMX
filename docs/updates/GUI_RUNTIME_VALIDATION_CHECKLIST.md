# AutoGMX v0.6.24 GUI practical runtime checklist

Candidate source tested on 2026-09-27; the software identity remains **0.6.23** until release synchronization. Automated offscreen PySide6 tests are recorded in the [V13 report](GUI_CONTRACT_V13_REPORT.md). The following **18 manual checks are pending**. Record OS, Python/PySide6, GROMACS version, input fixture, output path, and screenshots/logs before marking an item complete. A successful GUI click alone does not certify numerical GROMACS results; use the separate [real GROMACS validation checklist](../../REAL_GROMACS_VALIDATION_CHECKLIST.md).

Source-gate status for the tested v0.6.23 source identity: **PASS**. Focused V13 62 passed, supported GUI 266 passed, Analysis 874 passed/13 skipped/79 warnings, and full suite 3,862 passed/33 skipped/86 warnings/12 subtests passed; `compileall` exited 0. An earlier Git-archive run exposed a CRLF-sensitive test assertion; the affected packaging test was corrected and passed in both LF and CRLF trees. The version-synchronized final suite and archive checks remain for Task 10. Automated offscreen Qt behavior remains covered, while this practical desktop walkthrough is pending.

- [ ] 1. Launch the packaged GUI; record the displayed version and confirm the Analysis and Project pages open without an error.
- [ ] 2. In single-input Analysis, leave Output blank; run a small valid input and confirm `analysis_standalone/` is created beside the selected input.
- [ ] 3. In dataset/batch Analysis, leave Output blank; confirm the GUI shows `请选择批量分析的总输出目录。` before any worker starts.
- [ ] 4. Provide an explicit writable batch output root; confirm per-dataset analysis starts under that root.
- [ ] 5. Select Standalone RMSD `分析区间第一帧`; inspect report/provenance for `first_analyzed_frame` and the first analyzed frame after window/sampling.
- [ ] 6. Select Standalone RMSD `TPR 参考结构`; inspect report/provenance for `tpr`; if TPR use fails, confirm a clear failure instead of a first-frame fallback.
- [ ] 7. On Project, select first analyzed frame; confirm saved configuration and output use `first_analyzed_frame`.
- [ ] 8. On Project, select TPR; confirm saved configuration and output use `tpr` or clearly fail if unavailable.
- [ ] 9. Select each execution preset; verify frame caps 5000, 2500, and 0 respectively, with 0 processing all frames.
- [ ] 10. Manually enter a different frame cap (for example 800); verify the selector shows `自定义`, then restore 5000 and verify the named preset returns.
- [ ] 11. Inspect Distance: the checkbox and report say receptor–ligand COM distance; confirm the output remains distinct from minimum atom distance.
- [ ] 12. Inspect H-bond: the checkbox says receptor–ligand H-bonds and output/provenance identify the selected inter-group calculation.
- [ ] 13. Inspect RMSF: the checkbox describes fluctuation analysis; confirm generated receptor and available ligand series are labeled according to what was actually computed.
- [ ] 14. Configure a valid Reference/Comparator pair, turn automatic comparison off, complete the batch, and confirm no comparison auto-starts and the status says automatic comparison was disabled.
- [ ] 15. In that state, confirm a successful Reference is never shown as the reason comparison did not start (no `Reference 状态 succeeded` failure message).
- [ ] 16. With comparison-ready completed datasets, click `立即运行比较`; confirm the same comparison output/status appears as the automatic route and the button is unavailable during a running comparison.
- [ ] 17. Choose datasets with incompatible scientific identities; confirm manual and automatic comparison both reject or diagnose incompatibility without producing a misleading comparable result.
- [ ] 18. Inspect final provenance and reports for the selected RMSD reference, COM/Contacts/H-bond identities, geometry no-fit and SASA spatial semantics, dataset IDs, and comparison status.

For each run, retain the input identity, generated report/manifest, relevant logs and a brief observed-versus-expected note. Keep `SCIENTIFIC_RUNTIME_VALIDATION_GATE = USER_VALIDATION_REQUIRED / NOT RUN` until the real GROMACS matrix has been executed and reviewed.
