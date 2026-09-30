# Cross-tree comparison repair: independent follow-up findings

**Status:** recorded, not repaired in this P0. These issues are separate from
the provenance finalization failure and must not be used to downgrade or mask
the trusted-publication checks.

| Finding | Evidence class | Follow-up scope | Disposition here |
| --- | --- | --- | --- |
| `ONE_FRAME_DYNAMIC_ANALYSIS` / one-frame clustering | User-supplied run log and V16.1 issue list; the archive did not include source trajectories for independent replay. | Preflight/capability handling for a trajectory containing one frame; preserve explicit unavailable/invalid metric status instead of attempting unsupported PCA/clustering. | Not changed. No PCA, clustering, sampling, or metric algorithm changes. |
| `MISSING_GYRATE_GROUP` (`Cannot match group "Complex"`) | V16.1 issue list; not revalidated against the missing source workload in this checkout. | Resolve GROMACS group identity against the actual index/group registry and define a separate unsupported-group outcome. | Not changed. No group-selection or gyration algorithm changes. |
| `MISSING_ENERGY_TERM` | V16.1 issue list describes an EDR without expected terms such as Temperature, Density, Kinetic-En., and Volume; raw source EDR was not present for replay. | Discover available energy terms and report per-term `NOT_AVAILABLE` without treating absent terms as a failed analysis. | Not changed. No energy extraction or result-definition changes. |
| `HBOND_NO_DONOR_ACCEPTOR` | V16.1 issue list; input topology/ligand evidence was unavailable for independent validation. | Resolve donor/acceptor capability for the selected molecular components and expose an explicit unsupported/not-available state. | Not changed. No hydrogen-bond geometry or scientific identity changes. |

These follow-ups do not alter the P0 contract: external scientific inputs are
permitted only in their approved provenance roles; generated analysis files,
artifact records, and trusted comparison inputs remain strictly validated.
