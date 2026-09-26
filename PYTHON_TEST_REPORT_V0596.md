# AutoGMX 0.5.96 Python test report

Date: 2026-08-21

## Environment

- Python 3.12.13
- PySide6 6.11.1
- pytest 9.1.1
- Platform: Windows (`win32`)

## User failure evidence

- `vmd_launch.log` identified `VMD for WIN32, version 1.9.3`, about 4095 MB of address space and the terminal error `gromacsplugin) Error reading timestep, out of memory`.
- `viewer_session.json` recorded 183,703 atoms, 10,001 frames, `frame_step=1` and 33,069,846,654 bytes (about 30.80 GiB) of estimated VMD coordinate memory.
- GRO and XTC plugins had already recognized and read the inputs, so the evidence supports address-space exhaustion rather than damaged topology or trajectory files.

## TDD and focused verification

- The new test module first failed collection because `plan_vmd_frame_loading` did not exist.
- After the pure planner was added, its first 10 focused cases passed and the real user parameters resolved to `step=16`, about 626 loaded frames and about 1.93 GiB estimated viewer coordinate memory.
- Tcl, manifest metadata, same-version script-only cache refresh, strict 0.5.95-to-0.5.96 migration, incompatible-signature rejection, corrupt-output rejection, GUI wiring and manual high-risk behavior were then added.
- The VMD/Qt/worker focused set produced 63 passed in 3.71 seconds.
- After version and release metadata synchronization, the pre-report focused set produced 68 passed and one deliberate missing-report failure in 4.36 seconds. No production-code test failed.

## Compilation and complete pre-report verification

- All shipped package and root Python modules compiled without syntax errors.
- The complete pre-report suite produced 1002 passed, 12 passed subtests and one deliberate missing-report failure in 128.92 seconds. The only failure was `test_v0596_release_records_exist_and_are_discoverable`, because this measured report had not yet been created.

## Implemented safety behavior

- Automatic mode targets the smaller of 2 GiB or 20% of physical RAM and approximately 2,000 loaded frames; incomplete metadata falls back to at least `step=10`.
- Manual `step=1..10000` remains available, but a value exceeding the safe target requires explicit confirmation with “No” as the default.
- The resolved stride changes only `mol addfile ... step N` and viewer metadata. Full PBC-corrected trajectories, original trajectories, GROMACS commands, MD, analyses, `.cpt` files and checkpoints are unchanged.
- Changing the viewer stride rewrites only the Tcl script and its fingerprint. A 0.5.95 cache migrates only when every processing-signature field except the version is identical and every output fingerprint remains valid.

## Final report-present verification

- The final VMD/Qt/cache/release focused set produced 69 passed in 4.06 seconds.
- The final complete pytest suite produced 1003 passed plus 12 passed subtests in 115.33 seconds, with zero failures.

## Scope

No installed-VMD smoke test ran in this development environment. The user-machine check remains to extract 0.5.96 into a new directory, leave “VMD 加载步长” on “自动（推荐）”, reuse the existing project and retry the processed VMD button. Official 64-bit VMD remains recommended.
