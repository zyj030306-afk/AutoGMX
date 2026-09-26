# RMSD effective frame evidence — partial implementation

The existing preprocess_trajectory can now optionally capture effective frame
evidence using capture_effective_reference=True. Project analysis reads
analysis.capture_effective_reference; standalone exposes the same keyword.
Default remains false until RMSD reference/weighting integration is complete.

The source is md_fit.xtc after current preprocessing/window/stride. Index zero,
not a requested/nearest time, supplies coordinates. The artifact records actual
first/last time, frame count, atom count, SHA256, requested window, stride, PBC
and preprocessing fit policy. NPZ preserves reader float32 coordinates in
Angstrom; serialization is round-trip checked. Time is not shifted.

Real small TRR writer/reader tests passed for absent requested time (50000 ps
request, 50200 ps effective first frame) and sampling-policy identity changes.
No GROMACS RMSD numerical floor was measured; tolerance remains null.

This is preparatory evidence, NOT a completed first-frame RMSD implementation.
Standard gmx rms still uses its previous TPR reference and weighting default.
RMSF/Rg/SASA and their references were not replaced. No first output value is
edited or offset. The capture artifact is not yet a GROMACS -s input and does
not prove raw-source→effective sequence chemical/index identity.

Remaining: mass-preserving reference calculation, first-frame RMSD integration,
GUI mode, reference-aware comparison, legacy provenance, reference cache
invalidation gates, and numerical GROMACS integration tests. Archives not rebuilt.
