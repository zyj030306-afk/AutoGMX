# AutoGMX 0.5.98 Python test report

Date: 2026-08-24

## Environment

- Python 3.12.13
- PySide6 6.11.1
- pytest 9.1.1
- Platform: Windows (`win32`)

## Implemented behavior

- The analysis module parses only the selected TPR topology to estimate the number of protein chains. Two or more chains select multimer display by default; detection errors remain nonfatal and the checkbox stays user-controlled.
- Processed multimer display runs `whole → cluster(Complex) → mol-center → rot+trans fit`, then exports the first structure frame. Every conversion writes `System`, retaining solvent and ions while excluding them from the `Complex` clustering group.
- Raw VMD mode does not apply multimer aggregation or PBC correction and presents an explicit warning before continuing.
- Session signatures, manifests, Tcl output, and processing revision 2 distinguish monomer and multimer artifacts. Compatible revision-1 monomer caches migrate only after signature and output-fingerprint validation.

## Focused verification

- Protein-chain detection coverage produced 5 passed tests.
- Multimer backend coverage produced 12 passed tests.
- The integrated VMD regression set produced 75 passed tests.

## Complete pre-report verification

Command: `.test-venv\Scripts\python.exe -m pytest -q`

- 1045 passed
- 12 passed subtests
- 1 expected release-record failure
- Duration: 164.08 seconds

The sole failure was `test_v0598_release_records_exist_and_are_discoverable`, because this report and `MODIFIED_FILES_V0598.md` intentionally did not exist until the measured results were available.

## Final report-present verification

- Release contract: 3 passed in 0.67 seconds.
- Complete suite: 1046 passed plus 12 passed subtests, zero failures, in 156.11 seconds.

## Scope

No live installed-VMD or real GROMACS trajectory smoke test was performed in this development environment. The automated tests validate topology detection fallbacks, exact conversion command construction, complete-system selections, session/cache semantics, GUI wiring, and release packaging contracts. On the target machine, confirm that a known multimer starts playback as one aggregate in processed mode and compare with raw mode when evaluating possible PBC display artifacts.
