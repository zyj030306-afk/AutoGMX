# v0.6.29 native analysis input admission repair — validation status

Updated: 2026-10-02, Asia/Singapore. Runtime observations were collected on 2026-10-01.

## Evidence classification

- **REAL RUNTIME FAIL (v0.6.28):** UU inspection of the GUI/log showed the WT run exiting at 27.7% on the unregistered batch-distance `.sel`. Source roles displayed WT `09_md/md.{tpr,xtc,gro,edr}`; GROMACS identified 2025.1. The entire remote log was not transferred/hashed.
- **SYNTHETIC REPRODUCED:** Current-source diagnostic rejected `.sel`, then capabilities JSON after manually registering only `.sel` in a synthetic registry. No numerical process launched in either attempt.
- **TDD RED:** First native-helper suite: 15 failed, 4 passed before implementation. The real batch-helper/runner test reproduced the `.sel` rejection. Three additional pre-registration byte-substitution tests failed before the expected-content check was added.
- **FOCUSED PASS:** Initial focused native/binding/checkpoint/upgrade suites: 69 passed, 1 skipped. Skipped symlink IO is not PASS. After byte-substitution repair, all 23 native-helper tests passed.
- **FINAL FULL SUITE PASS:** `v0629-full-relative-final.xml` records **4,153 passed, 36 skipped, 0 failures/errors**, 1,688.617 seconds, completed 2026-10-01 19:36:47. This covers the final production code including the relative-target correction. Skipped tests are not runtime PASS. The earlier `v0629-full-final.xml` records 4,150 passed, 36 skipped before that correction.
- **RELATIVE-TARGET REPRODUCED/REPAIRED:** Three added regressions failed when the process CWD differed from the publication root. The helper validated a root-relative path but read/wrote the original CWD-relative path. Selection writing, fresh capability probing and validated-cache reading now use the canonical validated path; registration hashes and registers that same path. The tests also protect an unrelated same-named CWD file from modification. `relative-native-after.xml` records **85 passed, 1 skipped**, including both actual coordinators and the external checkpoint test; 19 warnings arose from synthetic XTC reader destruction. The skipped test requires Windows symlink permissions.
- **ADDITIONAL COORDINATOR PASS:** Two external synthetic tests use both actual native helpers through standalone and integrated coordinators and reach trusted publication. Initial external-test import/GRO fixture errors were corrected without production-source changes; final `coordinator-native-final2.xml` records 2 passed, 2 synthetic XTC-reader warnings.
- **ADDITIONAL CHECKPOINT PASS:** `native-checkpoint.xml` records 1 passed: a fresh boundary regenerates identical selection bytes and admits the validated probe cache; a real Python command checkpoint is reused with 0 new external launches and 1 checkpoint hit in the second session. This is not GROMACS numerical validation.
- **COMPILE/IDENTITY/LINK PASS:** 607 tracked Python sources compiled; archive Python compilation includes the new test. Release metadata consistency PASS at 0.6.29; 83 affected-document relative links checked, 0 missing; `git diff --check` passed.
- **PACKAGES PASS (integrity only):** Source ZIP: 1,047 file entries / 608 compiled Python files. Linux TAR.GZ: 991 file entries / 590 compiled Python files. The final code passes checksum, containment, task-file byte comparison, version and excluded-draft checks using `verify_v0629_archives.py`. Local packages are rebuilt to include this completed-gate report; their accompanying `.sha256` identifies the latest local archive. No Windows EXE or native Linux/HPC workload was built/executed.
- **REMOTE DEPLOYMENT OBSERVED / NUMERICAL RETEST INCOMPLETE:** On 2026-10-01, UU sent the source ZIP and `.sha256` to `DESKTOP-BEHPHH3`, `F:\gromacsWin\autogmx\1`. Transfer status showed both files sent, and the remote notification showed two files received. Explorer subsequently showed the extracted `AutoGMX-Source-v0.6.29` directory and its `AutoGMX.bat`. The deployed ZIP SHA-256 was `7ecd32500b2d7472d06656b437448d34ee6f4dd8b4b48521965d64a51a091eb6` (8,498,773 bytes); remote bytes have not been independently hashed. Its production source matches the final-code gate; subsequent local report-only rebuilds have a different archive hash. No v0.6.29 numerical run was started by the agent. The user stopped computer use with physical Esc after the launcher handoff. The computer-use skill prohibits terminal/batch execution through UI automation; manual launch and resumed UU control remain the next runtime steps. Current remote state after that stop has not been inspected.
- **MD:** Not started; reviewed heme/ligand chemistry and simulation protocol remain required.

## Repair and audit

Three source modules changed: bound input verification, actual capability probe/cache reader, and the actual batch-distance selection writer. Existing standalone and integrated pipelines already pass the bound runner to both helpers. The new narrow hooks apply there without separate coordinator implementations. Native augmented indices were already explicitly registered; trajectory/command outputs retain their existing admission. Other report-only text files are not promoted to numerical inputs. The separate MM/PBSA flow is not executed by the bound replica standard-analysis runner and has not been newly certified by this patch.

Automatic extension admission was removed. Independent `-sf` checking also prevents omission from `required_inputs` from bypassing the selection guard, including `can_resume`. Native admission verifies intended/parsed bytes, known parents, root containment and source stability, then rechecks the registered content. Capability lineage describes the frozen source context; executable/version facts remain in the probe JSON. Selection lineage uses actual topology/index parents.

No numerical command flag, selection expression, sampling definition or source coordinate changes were made. Existing platform text newline semantics are retained. Three user-owned draft plans remain untouched and are not task deliverables. No GitHub push is requested for this repair.

## Evidence files

External scratch: `../.validation-uu-v0628-20261001/` relative to this source checkout's parent workspace.

- `native-before.xml`, `native-race-before.xml`: failing gates before repair.
- `native-after.xml`: initial focused integration gate.
- `native-final.xml`: final native-helper gate.
- `coordinator-native-final2.xml`, `native-checkpoint.xml`: additional external checks described above.
- `v0629-full-final.xml`: completed pre-relative-correction full suite.
- `relative-native-before.xml`, `relative-native-after.xml`: relative-target reproduction and post-fix focused gate.
- `v0629-full-relative-final.xml`: completed final-code full gate.
- `REMOTE_V0629_RETEST.md`: deployed archive identity and observed transfer/extraction evidence.
- `verify_v0629_archives.py`: reproducible non-executing archive checks.
- `RUNTIME_DIAGNOSIS.md`: observed remote failure and evidence limitations.
- `best-pdb-preflight.json`: unchanged PDB's geometric/component preflight only, not a reviewed topology.
