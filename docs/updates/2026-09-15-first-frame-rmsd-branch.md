# First-frame RMSD branch (not full V3 acceptance)

analysis.standard.run_standard_analyses accepts explicit
rmsd_reference_mode=first_analyzed_frame only when
trajectory_preprocessed_time_range=True. Default remains tpr.

The new branch uses one MDAnalysis reader for frame zero and all measured
frames, TPR atom masses, a weighted Kabsch fit on the selected fit group and
weighted measurement without fitting the measurement group again. Outputs
remain XVG with simulation time in ps and RMSD in nm. No numerical first-point
overwriting/subtraction is performed. Failures propagate rather than invoking
the legacy TPR RMSD branch. Other metric branches are unchanged.

Provenance records calculation engine, weighting, mass source, first time,
fit/measure group and dataset_local reference scope. It explicitly records
gromacs_equivalence_verified=false.

Evidence:
- Computation/frame capture/preprocessing/raw plotting tests: 16 passed.
- Subsequent focused computation + writer tests: 5 passed (overlapping cases,
  not additive). Writer uses a controlled in-memory Universe, not a real TPR.
- A fixed protein with ligand translated 3 Angstrom gives 0.3 nm RMSD.
- Same-frame and rigid-body tests give numerical residual below the unit-test
  threshold of 1e-12; this is not a calibrated GROMACS acceptance tolerance.

Remaining: real TPR/GROMACS equivalence and serialization baseline, consistent
heavy-atom ligand selection, shared-reader batching for many metrics, dedicated
reference artifact/hash binding to the calculation, provenance-aware report
and comparison, GUI/standalone mode propagation, cache/migration behavior, and
the new default. P450 has not been modified. No installer was regenerated.
