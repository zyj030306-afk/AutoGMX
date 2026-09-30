# V17 trajectory capability implementation plan

The user-provided V17 specification is the approved behavior contract. Keep
the existing trajectory preprocessing, sampling, PBC and numerical algorithms.

1. Record a source-first pre-repair audit in `docs/updates`.
2. Add one immutable capability profile based on selected-interval metadata,
   then reconcile it against materialized role-specific frame evidence.
   Preserve requested analyses; gate degenerate dynamic analyses in a realized
   selection and record machine-readable reasons.
3. Propagate snapshot/temporal semantics through results and comparison.
   Reject snapshot-versus-trajectory mean comparison; do not guess unknown
   legacy semantics.
4. Render finite one-point XVG data with a visible marker and snapshot label;
   never render an apparently normal empty plot or one-point trend/SD claim.
5. Add focused tests before/with implementation, run the complete test suite
   and `compileall`, document source and runtime gates.
6. Build and verify source and Linux archives from the tested tree, then push
   the completed commit(s) to GitHub as requested.
