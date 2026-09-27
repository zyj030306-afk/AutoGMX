# AutoGMX 0.5.97 Python test report

Date: 2026-08-21

## Environment

- Python 3.12.13
- PySide6 6.11.1
- pytest 9.1.1
- Platform: Windows (`win32`)

## User evidence and root cause

- The 0.5.96 session recorded `viewer_frame_step=16`, an estimated 626 loaded frames and about 1.93 GiB of viewer coordinate memory.
- The latest processed VMD launch completed without `out of memory` and printed `AutoGMX VMD session loaded: 173 frames` plus `AutoGMX VMD frame step: 16`.
- The window remained at the first frame because generated Tcl contained `animate style Loop` and `animate goto 0` but no command that started playback.
- Solvent and ion atoms were already retained in the structure/trajectory and had VMD representations; their initial visible flag was fixed to zero.

## TDD and focused verification

- The new core tests initially produced 14 expected failures for the absent visibility keyword, session metadata, guarded autoplay and processing-revision cache behavior.
- After implementation, the complete VMD entry-point set produced 67 passed; the independent GUI/Qt/thread set produced 54 passed.
- The root-agent integrated VMD/GUI/release/installer/packaging set produced 107 passed and one deliberate missing-report failure in 7.00 seconds. The only failure was this report not yet existing.
- Package and root Python compilation completed without syntax errors.

## Implemented viewer behavior

- The new checkbox `打开 VMD 时显示溶剂和离子` defaults to unchecked. Checked and unchecked modes retain every solvent/ion atom; only water/ion representation visibility changes.
- Multi-frame Tcl sessions now load with `waitfor all`, create representations, select Loop, return to frame zero, reset the view and then conditionally execute `animate forward` when more than one frame exists.
- Users retain native VMD pause, direction and speed controls. Single-frame sessions remain static.
- Processed, raw and equal-weight ensemble entry points share the same worker/session path and viewer state.

## Cache and scientific invariants

- `vmd_processing_revision=1` is now the full-trajectory processing boundary. The diagnostic app version remains in metadata but no longer changes the processing signature.
- Real 0.5.95/0.5.96 manifests migrate only when legacy signatures, every processing field and every output fingerprint validate. Pipeline changes, corrupt outputs or invalid signatures force a rebuild.
- Checkbox and autoplay changes rewrite only Tcl, its fingerprint and viewer metadata. Automatic frame stride, memory planning, GROMACS commands, PBC outputs, original trajectories, MD, analyses, `.cpt` files, checkpoints and numerical results remain unchanged.

## Complete pre-report verification

- The complete pre-report suite produced 1025 passed, 12 passed subtests and one deliberate missing-report failure in 121.39 seconds.
- The only failure was `test_v0597_release_records_exist_and_are_discoverable`, because this measured report had not yet been created.

## Final report-present verification

- The final integrated VMD/GUI/release/installer/packaging set produced 108 passed in 6.90 seconds.
- The final complete pytest suite produced 1026 passed plus 12 passed subtests in 120.94 seconds, with zero failures.

## Scope

No real installed-VMD smoke test ran in the development environment. User-machine verification must confirm that the 0.5.97 processed session begins playback after loading and that the checkbox controls only initial solvent/ion visibility. Official 64-bit VMD remains recommended for large trajectories.
