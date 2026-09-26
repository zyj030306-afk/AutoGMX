"""Scientific trust validators for explicit AnalysisResult evidence.

The validators deliberately return the existing :class:`AnalysisStatus`
values.  They do not create a second trust state machine; the adapter uses the
result to decide whether the ordinary numerical result is interpretable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import json
import re
from typing import Any, Mapping, Sequence

from .result_model import AnalysisStatus
from .scientific_identity import SASA_IMAGE_POLICY_ID
from .trajectory_roles import METRIC_TRAJECTORY_ROLES


@dataclass(frozen=True)
class ScientificValidationResult:
    status: AnalysisStatus
    code: str
    message: str
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", AnalysisStatus(self.status))
        if not str(self.code).strip() or not str(self.message).strip():
            raise ValueError("scientific validation code/message must be nonblank")

    @property
    def allows_scientific_interpretation(self) -> bool:
        return self.status in {AnalysisStatus.SUCCESS, AnalysisStatus.WARNING}

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "code": self.code,
            "message": self.message,
            "details": dict(self.details),
            "allows_scientific_interpretation": self.allows_scientific_interpretation,
        }


def _pass(message: str, **details: Any) -> ScientificValidationResult:
    return ScientificValidationResult(AnalysisStatus.SUCCESS, "VALIDATION_PASS", message, details)


def _suspect(code: str, message: str, **details: Any) -> ScientificValidationResult:
    return ScientificValidationResult(AnalysisStatus.SUSPECT, code, message, details)


def _invalid(code: str, message: str, **details: Any) -> ScientificValidationResult:
    return ScientificValidationResult(AnalysisStatus.INVALID, code, message, details)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _version_year(value: Any) -> int | None:
    # Version banners commonly use ``GROMACS version: 2024.3``; the colon
    # must be accepted as a boundary just like whitespace.
    match = re.search(r"(?:^|[\s:])(\d{4})(?:\.|\s|$)", str(value or ""))
    return int(match.group(1)) if match else None


class TrajectoryScientificValidator:
    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        pipeline = str(data.get("pbc_pipeline") or data.get("pipeline") or "")
        lowered = pipeline.casefold()
        if "center" in lowered and "nojump" in lowered and lowered.index("center") < lowered.index("nojump"):
            return _invalid("PBC_PIPELINE_ORDER_INVALID", "Trajectory pipeline centers before nojump")
        if "-skip" in lowered and "nojump" in lowered and lowered.index("-skip") < lowered.index("nojump"):
            return _invalid("PBC_DOWNSAMPLING_BEFORE_RECONSTRUCTION", "Trajectory was downsampled before PBC continuity reconstruction")
        if data.get("effective_pbc_reference") is not None and not data.get("effective_pbc_reference_sha256"):
            return _suspect("PBC_REFERENCE_IDENTITY_MISSING", "Effective PBC reference path is recorded without a content identity")
        return _pass("Trajectory PBC and fit policy are internally consistent")


class TrajectoryRoleProvenanceValidator:
    """Ensure the recorded trajectory role matches the actual command fit."""

    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        parameters = _mapping(data.get("parameters")) or data
        trajectory_policy = _mapping(data.get("trajectory_policy"))
        role = str(
            parameters.get("trajectory_role")
            or trajectory_policy.get("metric_trajectory_role")
            or ""
        )
        if not role:
            return _suspect("TRAJECTORY_PROVENANCE_INCOMPLETE", "Trajectory role is not recorded")
        known_roles = set(METRIC_TRAJECTORY_ROLES.values())
        if role not in known_roles:
            return _invalid(
                "TRAJECTORY_PROVENANCE_ROLE_UNKNOWN",
                "Trajectory role is not one of the canonical Analysis roles",
                trajectory_role=role,
                known_roles=sorted(known_roles),
            )
        policy_role = trajectory_policy.get("metric_trajectory_role")
        parameter_role = parameters.get("trajectory_role")
        metric_policy = _mapping(parameters.get("metric_pbc_policy"))
        definition = _mapping(parameters.get("trajectory_definition"))
        role_evidence = [
            value for value in (
                policy_role, parameter_role, metric_policy.get("trajectory_role"),
                definition.get("role"),
            ) if value not in {None, ""}
        ]
        if any(str(value) != role for value in role_evidence):
            return _invalid(
                "TRAJECTORY_PROVENANCE_INCONSISTENT",
                "Trajectory role evidence differs across plan, metric PBC policy and trajectory definition",
                trajectory_role=role, role_evidence=role_evidence,
            )
        fit = _mapping(data.get("fit"))
        applied_evidence = [
            value for value in (
                fit.get("applied"), parameters.get("fit_applied"),
                definition.get("fitting_applied"),
            ) if value is not None
        ]
        if any(type(value) is not bool for value in applied_evidence) or len(set(applied_evidence)) > 1:
            return _invalid(
                "TRAJECTORY_PROVENANCE_INCONSISTENT",
                "Explicit fit-applied evidence is malformed or contradictory",
                trajectory_role=role, fit_applied_evidence=applied_evidence,
            )
        fit_applied = applied_evidence[0] if applied_evidence else None
        fit_group_evidence = [
            str(value) for value in (
                fit.get("group"), parameters.get("fit_group"), definition.get("fit_group"),
            ) if value not in {None, ""}
        ]
        fit_reference_evidence = [
            str(value) for value in (
                fit.get("reference"), parameters.get("fit_reference"), definition.get("fit_reference"),
            ) if value not in {None, ""}
        ]
        if len(set(fit_group_evidence)) > 1 or len(set(fit_reference_evidence)) > 1:
            return _invalid(
                "TRAJECTORY_PROVENANCE_INCONSISTENT",
                "Fit group or fit reference evidence contradicts across provenance fields",
                trajectory_role=role,
                fit_group_evidence=fit_group_evidence,
                fit_reference_evidence=fit_reference_evidence,
            )
        fit_group = fit_group_evidence[0] if fit_group_evidence else None
        fit_reference = fit_reference_evidence[0] if fit_reference_evidence else None
        command = _mapping(parameters.get("actual_command") or data.get("actual_command"))
        argv = [str(item) for item in (command.get("argv") or ())]
        command_fit_flags = command.get("fit_flags", command.get("fit_flag", ()))
        if not isinstance(command_fit_flags, Sequence) or isinstance(command_fit_flags, (str, bytes)):
            command_fit_flags = ()
        if role == "geometry" and (
            fit_applied is True
            or fit_group not in {None, ""}
            or fit_reference not in {None, ""}
            or any(str(flag) == "-fit" for flag in command_fit_flags)
            or "-fit" in argv
        ):
            return _invalid(
                "TRAJECTORY_PROVENANCE_INCONSISTENT",
                "Geometry metrics record or execute a metric-specific fit",
                trajectory_role=role, fit_applied=fit_applied,
                fit_group=fit_group, fit_reference=fit_reference,
                fit_flags=list(command_fit_flags),
            )
        if role == "geometry" and fit_applied is not False:
            return _invalid(
                "TRAJECTORY_PROVENANCE_INCONSISTENT",
                "Geometry trajectory must explicitly record fitting_applied=false",
                trajectory_role=role, fit_applied=fit_applied,
            )
        if role == "geometry" and (
            not definition
            or definition.get("role") != "geometry"
            or definition.get("fitting_applied") is not False
        ):
            return _invalid(
                "TRAJECTORY_PROVENANCE_INCONSISTENT",
                "Geometry trajectory definition must explicitly separate its role and no-fit semantics",
                trajectory_role=role,
                definition_role=definition.get("role"),
                definition_fitting_applied=definition.get("fitting_applied"),
            )
        if role == "aligned" and fit_applied is not True:
            return _invalid(
                "TRAJECTORY_PROVENANCE_INCONSISTENT",
                "Aligned trajectory must explicitly record that fitting was applied",
                trajectory_role=role, fit_applied=fit_applied,
            )
        parameter_path = parameters.get("trajectory_path")
        command_path = None
        if "-f" in argv and argv.index("-f") + 1 < len(argv):
            command_path = argv[argv.index("-f") + 1]
        recorded_path = trajectory_policy.get("metric_trajectory_path") or parameter_path
        if command_path and recorded_path:
            try:
                from pathlib import Path
                if Path(command_path).resolve() != Path(str(recorded_path)).resolve():
                    return _invalid(
                        "TRAJECTORY_PROVENANCE_INCONSISTENT",
                        "Actual command trajectory path differs from role provenance",
                        command_path=command_path, recorded_path=str(recorded_path),
                    )
            except OSError:
                if str(command_path) != str(recorded_path):
                    return _invalid(
                        "TRAJECTORY_PROVENANCE_INCONSISTENT",
                        "Actual command trajectory path differs from role provenance",
                        command_path=command_path, recorded_path=str(recorded_path),
                    )
        return _pass("Trajectory role, fit semantics and resolved command are consistent", trajectory_role=role)


class SamplingScientificValidator:
    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        actual = _mapping(data.get("actual_sampling") or data.get("actual"))
        status = str(actual.get("time_axis_status") or actual.get("status") or "").upper()
        if status in {"TIME_RESET", "NON_MONOTONIC", "NON_MONOTONIC_TIME_AXIS", "NONFINITE_TIME_AXIS"}:
            return _invalid("NON_MONOTONIC_TIME_AXIS", "Actual trajectory timestamps are not a valid monotonic scientific axis", time_axis_status=status)
        if status in {"DUPLICATE_TIMESTAMP", "DUPLICATE_TIMESTAMPS", "UNEXPECTED_TIME_GAP"}:
            return _suspect("SAMPLING_TIME_AXIS_SUSPECT", "Actual trajectory timestamps contain duplicate or unexpected gaps", time_axis_status=status)
        actual_count = actual.get("frame_count", actual.get("actual_frame_count"))
        recorded = data.get("recorded_frame_count", data.get("estimated_analyzed_frames"))
        if actual_count is not None and recorded is not None:
            try:
                if int(actual_count) != int(recorded):
                    return _suspect("SAMPLING_PROVENANCE_MISMATCH", "Actual and recorded frame counts differ", actual_frame_count=int(actual_count), recorded_frame_count=int(recorded))
            except (TypeError, ValueError):
                return _suspect("SAMPLING_PROVENANCE_MISMATCH", "Frame count evidence is not numeric")
        return _pass("Sampling evidence is monotonic and consistent with the recorded policy")


class RMSDScientificValidator:
    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        if str(data.get("reference_mode") or "") != "first_analyzed_frame":
            return _pass("RMSD uses the recorded reference mode")
        baseline = data.get("first_frame_rmsd_nm", data.get("baseline_rmsd_nm"))
        if baseline is None:
            return _suspect("RMSD_REFERENCE_BASELINE_UNVERIFIED", "First-analyzed-frame RMSD baseline evidence is missing")
        try:
            value = float(baseline)
        except (TypeError, ValueError):
            return _invalid("RMSD_REFERENCE_BASELINE_INVALID", "First-frame RMSD baseline is not numeric")
        if not math.isfinite(value) or value < 0:
            return _invalid(
                "RMSD_REFERENCE_BASELINE_INVALID",
                "First-frame RMSD baseline must be finite and non-negative",
                baseline_rmsd_nm=value,
            )
        calibration = _mapping(data.get("rmsd_zero_tolerance_evidence"))
        if not calibration:
            return _suspect(
                "RMSD_ZERO_TOLERANCE_UNCALIBRATED",
                "First-analyzed-frame RMSD lacks structured tolerance calibration evidence",
            )
        try:
            if calibration.get("type") != "InternalSameFrameZeroTolerance":
                raise ValueError("wrong tolerance type")
            if calibration.get("independent_of_observed_baseline") is not True:
                raise ValueError("calibration is not independent of the observed baseline")
            required_text = (
                "calibration_method", "calibration_fixture", "trajectory_format",
                "coordinate_precision", "tool", "tool_version",
            )
            if any(not str(calibration.get(key) or "").strip() for key in required_text):
                raise ValueError("calibration metadata is incomplete")
            if calibration.get("calibration_method") != "float64_forward_error_bound_v1":
                raise ValueError("calibration method is not recognized")
            model = _mapping(calibration.get("model_parameters"))
            from .first_frame_rmsd import internal_same_frame_zero_tolerance_nm

            expected_tolerance = internal_same_frame_zero_tolerance_nm(
                float(model.get("coordinate_scale_angstrom")),
                int(model.get("fit_atom_count")),
                int(model.get("measurement_atom_count")),
            )
            if int(model.get("operation_count")) != (
                int(model.get("fit_atom_count"))
                + int(model.get("measurement_atom_count"))
            ):
                raise ValueError("operation count differs from the recorded selections")
            import sys
            if float(model.get("float64_epsilon")) != sys.float_info.epsilon:
                raise ValueError("machine epsilon differs from the calibrated model")
            if float(model.get("safety_factor")) != 16.0:
                raise ValueError("numerical safety factor differs from the calibrated model")
            if float(model.get("coordinate_to_nm")) != 0.1:
                raise ValueError("coordinate conversion differs from the calibrated model")
            tolerance = float(calibration.get("threshold_nm"))
            if not math.isfinite(tolerance) or tolerance < 0 or not math.isclose(
                tolerance, expected_tolerance, rel_tol=1e-12, abs_tol=0.0,
            ):
                raise ValueError("threshold does not match the independent error model")
            recorded_tolerance = data.get("internal_same_frame_zero_tolerance_nm")
            if recorded_tolerance is None or not math.isclose(
                float(recorded_tolerance), tolerance, rel_tol=1e-12, abs_tol=0.0,
            ):
                raise ValueError("recorded internal threshold differs from calibration evidence")
        except (TypeError, ValueError, OverflowError) as exc:
            return _suspect(
                "RMSD_ZERO_TOLERANCE_UNCALIBRATED",
                "First-analyzed-frame RMSD tolerance evidence is missing, untrusted, or inconsistent",
                calibration_error=str(exc),
            )
        if value > tolerance:
            return _suspect("RMSD_REFERENCE_BASELINE_INVALID", "First-analyzed-frame RMSD is not within the recorded numerical tolerance", baseline_rmsd_nm=value, tolerance_nm=tolerance)
        return _pass(
            "First-analyzed-frame RMSD baseline is within the independent internal numerical bound",
            baseline_rmsd_nm=value,
            tolerance_nm=tolerance,
        )


class SASASurfaceScientificValidator:
    """Fail closed on invalid complex surface membership and actual SASA argv."""

    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        parameters = _mapping(data.get("parameters")) or data
        pbc_validation = MetricPBCScientificValidator().validate({
            "analysis": "sasa", "parameters": parameters,
        })
        if pbc_validation.status is not AnalysisStatus.SUCCESS:
            return pbc_validation
        surface = str(parameters.get("surface_selection") or "")
        output = str(parameters.get("output_selection") or "")
        isolated = bool(parameters.get("isolated"))
        if not isolated:
            spatial_validation = SASASurfaceGeometryValidator().validate(data)
            if spatial_validation.status is not AnalysisStatus.SUCCESS:
                return spatial_validation
        command = _mapping(parameters.get("actual_command"))
        argv = [str(item) for item in (command.get("argv") or ())]
        expected_surface = f'group "{surface}"'
        expected_output = f'group "{output}"'
        if (
            "-surface" not in argv
            or argv.index("-surface") + 1 >= len(argv)
            or argv[argv.index("-surface") + 1] != expected_surface
            or "-output" not in argv
            or argv.index("-output") + 1 >= len(argv)
            or argv[argv.index("-output") + 1] != expected_output
        ):
            return _invalid("SASA_COMMAND_PROVENANCE_MISMATCH", "SASA surface/output argv differs from provenance")
        for flag, key, convert in (
            ("-probe", "probe_radius_nm", float),
            ("-ndots", "ndots", int),
        ):
            requested = parameters.get(key)
            if requested is None:
                if flag in argv:
                    return _invalid("SASA_COMMAND_PROVENANCE_MISMATCH", f"{flag} is present but provenance records backend default")
                continue
            try:
                actual = convert(argv[argv.index(flag) + 1])
                expected = convert(requested)
            except (ValueError, IndexError, TypeError):
                return _invalid("SASA_COMMAND_PROVENANCE_MISMATCH", f"{flag} is missing or invalid")
            if actual != expected:
                return _invalid("SASA_COMMAND_PROVENANCE_MISMATCH", f"{flag} differs from provenance")
        output_atoms = {int(item) for item in (parameters.get("output_atom_indices") or ())}
        if not output_atoms:
            return _invalid("SASA_OUTPUT_NOT_SUBSET_OF_SURFACE", "SASA output has no verified atom membership")
        if isolated:
            if surface != output:
                return _invalid("SASA_CONTEXT_SELECTION_INVALID", "Isolated SASA must use its own output group as surface")
            whole = _mapping(parameters.get("component_whole_definition"))
            if whole.get("status") != AnalysisStatus.SUCCESS.value:
                return _invalid(
                    str(whole.get("code") or "COMPONENT_WHOLE_EVIDENCE_MISSING"),
                    str(whole.get("message") or "Isolated SASA lacks valid component-whole evidence"),
                )
            if parameters.get("observable_type") != "isolated_ligand_sasa":
                return _invalid("SASA_OBSERVABLE_TYPE_INVALID", "Isolated ligand SASA observable type is missing or incorrect")
            return _pass("Isolated ligand selection, component-whole evidence, and command are verified")
        definition = _mapping(parameters.get("surface_definition"))
        if surface != "SASA_Surface" or definition.get("status") != "VALID":
            return _invalid("SASA_SURFACE_UNAVAILABLE", "Canonical complex-context SASA surface is unavailable")
        surface_atoms = {int(item) for item in (definition.get("surface_atoms") or ())}
        if (
            not surface_atoms
            or int(definition.get("surface_atom_count") or -1) != len(surface_atoms)
            or definition.get("bulk_solvent_overlap_atoms")
        ):
            return _invalid("SASA_SURFACE_UNAVAILABLE", "SASA surface is empty, inconsistent, or includes bulk solvent")
        if not output_atoms <= surface_atoms:
            return _invalid("SASA_OUTPUT_NOT_SUBSET_OF_SURFACE", "SASA output is not a subset of the canonical surface")
        components = _mapping(definition.get("surface_components"))
        required = (
            *tuple(definition.get("required_ligand_groups") or ()),
            *tuple(definition.get("required_cofactor_groups") or ()),
        )
        if any(int(components.get(group) or 0) < 1 for group in required):
            return _invalid("SASA_SURFACE_REQUIRED_COMPONENT_MISSING", "Required ligand or cofactor is absent from the surface")
        if parameters.get("p450_mode") is True and int(definition.get("heme_atom_count") or 0) < 1:
            return _invalid("SASA_HEME_MISSING", "P450 SASA surface omits HEME")
        return _pass("Canonical SASA surface, output subset and actual command are verified")


class ComponentWholeValidator:
    """Validate an isolated component on the actual geometry trajectory.

    An NDX group or the mere existence of GeometryAnalysisTrajectory is not
    evidence that a molecule is whole.  This validator binds the one-based NDX
    membership to the topology, requires one connected/residue component, and
    inspects every selected coordinate in every frame for finiteness and a
    periodic split.
    """

    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        from pathlib import Path

        parameters = _mapping(_mapping(evidence).get("parameters")) or _mapping(evidence)
        selection = str(parameters.get("selection") or parameters.get("output_selection") or "")
        index_path = Path(str(parameters.get("index_path") or ""))
        topology_path = Path(str(parameters.get("topology_path") or ""))
        trajectory_path = Path(str(parameters.get("trajectory_path") or ""))
        if parameters.get("trajectory_role") != "geometry":
            return _invalid("COMPONENT_WHOLE_TRAJECTORY_INVALID", "Isolated component validation requires GeometryAnalysisTrajectory")
        if not selection or not index_path.is_file() or not topology_path.is_file() or not trajectory_path.is_file():
            return _invalid("COMPONENT_WHOLE_EVIDENCE_MISSING", "Component selection, NDX, topology, or geometry trajectory is unavailable")
        try:
            from workflow.system_builder import read_index_atom_groups
            actual = [int(item) for item in (read_index_atom_groups(index_path).get(selection) or ())]
            claimed = [int(item) for item in (parameters.get("atom_indices") or parameters.get("output_atom_indices") or ())]
        except (OSError, TypeError, ValueError) as exc:
            return _invalid("COMPONENT_MEMBERSHIP_INVALID", "Component NDX membership cannot be read", error=str(exc))
        if not actual or len(actual) != len(set(actual)) or (claimed and actual != claimed):
            return _invalid(
                "COMPONENT_MEMBERSHIP_INVALID",
                "Actual one-based NDX membership is empty, duplicated, or differs from provenance",
                selection=selection, actual_atom_indices=actual, claimed_atom_indices=claimed,
            )
        from .periodic_assembly import COMPONENT_WHOLE_POLICY_VERSION, _minimum_image, validate_sasa_component_topology
        topology = validate_sasa_component_topology(
            topology_path, anchor_components=(),
            components=({"component_id": selection, "role": "isolated_component", "atom_indices": actual},),
        )
        if topology.get("status") != "VALID":
            return _invalid(
                "COMPONENT_NOT_WHOLE",
                str(topology.get("reason") or "Selected component is not one topology-coherent unit"),
                topology_validation=dict(topology),
            )
        try:
            import MDAnalysis as mda
            import numpy as np

            universe = mda.Universe(str(topology_path), str(trajectory_path))
            try:
                indices = np.asarray(actual, dtype=np.int64) - 1
                if np.any(indices < 0) or np.any(indices >= universe.atoms.n_atoms):
                    return _invalid("COMPONENT_MEMBERSHIP_INVALID", "Component NDX membership is outside the topology atom range")
                selected = {int(item) for item in indices}
                selected_atoms = universe.atoms[indices]
                residue_members = {
                    int(atom.index)
                    for residue in selected_atoms.residues
                    for atom in residue.atoms
                }
                missing_residue_atoms = sorted(residue_members - selected)
                bonded_outside: set[int] = set()
                try:
                    for bond in universe.bonds:
                        left, right = (int(atom.index) for atom in bond.atoms)
                        if left in selected and right not in selected:
                            bonded_outside.add(right)
                        if right in selected and left not in selected:
                            bonded_outside.add(left)
                except Exception:
                    bonded_outside = set()
                if missing_residue_atoms or bonded_outside:
                    return _invalid(
                        "COMPONENT_SELECTION_INCOMPLETE",
                        "Selected NDX group does not cover the whole intended topology residue/component",
                        missing_one_based_atom_indices=[item + 1 for item in sorted(set(missing_residue_atoms) | bonded_outside)],
                        selected_one_based_atom_indices=actual,
                    )
                frames = 0
                ambiguous_frames: set[int] = set()
                for timestep in universe.trajectory:
                    frames += 1
                    coordinates = np.asarray(universe.atoms.positions, dtype=np.float64)[indices]
                    if not np.all(np.isfinite(coordinates)):
                        return _invalid("COMPONENT_COORDINATES_NONFINITE", "Selected component has non-finite geometry coordinates", frame=frames - 1)
                    if len(indices) > 1:
                        cell = np.asarray(timestep.triclinic_dimensions, dtype=np.float64)
                        if cell.shape != (3, 3) or not np.all(np.isfinite(cell)) or abs(float(np.linalg.det(cell))) <= np.finfo(float).tiny:
                            return _invalid("COMPONENT_WHOLE_UNVERIFIABLE", "A finite non-singular box is required to verify component wholeness", frame=frames - 1)
                        displacement = coordinates[1:] - coordinates[0]
                        tolerance = np.finfo(np.float32).eps * max(1.0, float(np.max(np.abs(cell)))) * 128.0
                        for delta in displacement:
                            nearest, _shift, tie = _minimum_image(delta, cell)
                            # A tied nearest lattice branch cannot prove a
                            # unique whole representation.  Do not arbitrarily
                            # reject one equal-distance representative either.
                            if float(np.linalg.norm(delta)) > float(np.linalg.norm(nearest)) + tolerance:
                                return _invalid("COMPONENT_NOT_WHOLE", "Selected component is split across periodic images on GeometryAnalysisTrajectory", frame=frames - 1)
                            if tie or not np.allclose(delta, nearest, rtol=0.0, atol=tolerance):
                                ambiguous_frames.add(frames - 1)
                if frames < 1:
                    return _invalid("COMPONENT_WHOLE_UNVERIFIABLE", "GeometryAnalysisTrajectory has no frames")
                if ambiguous_frames:
                    return _suspect(
                        "COMPONENT_WHOLE_AMBIGUOUS", "Component wholeness has tied or precision-indistinguishable periodic images",
                        ambiguous_frames=sorted(ambiguous_frames),
                    )
            finally:
                universe.trajectory.close()
        except Exception as exc:
            return _invalid("COMPONENT_WHOLE_UNVERIFIABLE", "Component-whole geometry evidence could not be verified", error=str(exc))
        return _pass(
            "Actual NDX membership, topology coherence, finite coordinates, and component wholeness are verified",
            selection=selection, atom_indices=actual, frame_count=frames,
            topology_validation=dict(topology), trajectory_role="geometry",
            definition_version=COMPONENT_WHOLE_POLICY_VERSION,
            index_path=str(index_path), topology_path=str(topology_path),
            trajectory_path=str(trajectory_path),
        )


class SASASurfaceGeometryValidator:
    """Require a role-matched, un-fitted and membership-complete spatial surface."""

    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        parameters = _mapping(data.get("parameters")) or data
        trajectory_policy = _mapping(data.get("trajectory_policy"))
        spatial = _mapping(parameters.get("sasa_spatial_definition"))
        if not spatial:
            return _invalid(
                "SASA_SURFACE_SPATIAL_VALIDATION_MISSING",
                "No SASA spatial assembly definition is recorded",
            )
        status = str(spatial.get("status") or "")
        code = str(spatial.get("code") or "")
        if status != "VALID":
            if code == "SASA_COMPONENT_NOT_TRANSLATION_COHERENT":
                return _invalid(code, str(spatial.get("reason") or "SASA component topology is not translation coherent"))
            if code == "SASA_ASSEMBLY_POLICY_UNSUPPORTED":
                return _invalid(code, str(spatial.get("reason") or "SASA assembly policy is unsupported"))
            return _invalid(
                "SASA_SURFACE_PBC_SPLIT",
                str(spatial.get("reason") or code or "SASA surface spatial assembly failed"),
                assembly_status=status, assembly_code=code,
            )
        if spatial.get("image_policy_id") != SASA_IMAGE_POLICY_ID:
            return _invalid(
                "SASA_IMAGE_POLICY_ID_INVALID",
                "SASA spatial assembly does not expose the canonical per-frame image policy",
                image_policy_id=spatial.get("image_policy_id"),
            )
        if (
            spatial.get("trajectory_role") != "SASAAnalysisTrajectory"
            or spatial.get("fitting_applied") is not False
            or spatial.get("box_preserved") is not True
            or spatial.get("atom_order_preserved") is not True
            or spatial.get("parent_role") != "geometry"
            or spatial.get("parent_sha256") != parameters.get("trajectory_parent_sha256")
        ):
            return _invalid(
                "SASA_SURFACE_GEOMETRY_INVALID",
                "SASA trajectory role, fit state, box or atom ordering is not verified",
            )
        from pathlib import Path
        spatial_path_text = str(spatial.get("path") or "")
        if not spatial_path_text:
            return _invalid(
                "SASA_SURFACE_GEOMETRY_INVALID",
                "Complex-context SASA requires a materialized spatial trajectory path",
            )
        spatial_path = Path(spatial_path_text)
        command = _mapping(parameters.get("actual_command"))
        argv = [str(item) for item in (command.get("argv") or ())]
        command_path = None
        if "-f" in argv and argv.index("-f") + 1 < len(argv):
            command_path = Path(argv[argv.index("-f") + 1])
        parameter_path_text = str(parameters.get("trajectory_path") or "")
        parameter_path = Path(parameter_path_text) if parameter_path_text else None
        role_path_text = str(trajectory_policy.get("metric_trajectory_path") or "")
        role_path = Path(role_path_text) if role_path_text else None
        try:
            same_command_path = command_path is not None and command_path.resolve() == spatial_path.resolve()
            same_parameter_path = parameter_path is not None and parameter_path.resolve() == spatial_path.resolve()
            same_role_path = role_path is not None and role_path.resolve() == spatial_path.resolve()
        except OSError:
            same_command_path = command_path == spatial_path
            same_parameter_path = parameter_path == spatial_path
            same_role_path = role_path == spatial_path
        if (
            not spatial_path.is_file() or not same_command_path or not same_parameter_path
            or not same_role_path
            or parameters.get("trajectory_role") != "SASAAnalysisTrajectory"
            or trajectory_policy.get("metric_trajectory_role") != "SASAAnalysisTrajectory"
        ):
            return _invalid(
                "SASA_TRAJECTORY_IDENTITY_MISMATCH",
                "Complex-context SASA command, role evidence, provenance, and spatial definition do not name the same materialized trajectory",
                spatial_path=str(spatial_path), command_path=str(command_path or ""),
                provenance_path=str(parameter_path or ""), role_path=str(role_path or ""),
            )
        from .provenance import hash_file_sha256
        actual_sha256 = hash_file_sha256(spatial_path)
        if (
            not spatial.get("sha256")
            or spatial.get("sha256") != actual_sha256
            or parameters.get("trajectory_sha256") != actual_sha256
            or trajectory_policy.get("metric_trajectory_sha256") != actual_sha256
        ):
            return _invalid(
                "SASA_TRAJECTORY_IDENTITY_MISMATCH",
                "Complex-context SASA trajectory content differs from spatial/provenance evidence",
                actual_sha256=actual_sha256,
                spatial_sha256=spatial.get("sha256"),
                provenance_sha256=parameters.get("trajectory_sha256"),
                role_sha256=trajectory_policy.get("metric_trajectory_sha256"),
            )
        membership = _mapping(parameters.get("surface_definition"))
        expected_hash = membership.get("surface_membership_sha256")
        spatial_hash = spatial.get("membership_sha256")
        if not expected_hash or spatial_hash != expected_hash:
            return _invalid(
                "SASA_SURFACE_SPATIAL_IDENTITY_MISMATCH",
                "SASA spatial assembly membership differs from the canonical surface",
            )
        component_counts = _mapping(spatial.get("component_atom_counts"))
        if (
            not component_counts
            or sum(int(value) for value in component_counts.values())
            != int(spatial.get("surface_atom_count") or -1)
        ):
            return _invalid(
                "SASA_SURFACE_GEOMETRY_INVALID",
                "SASA spatial components do not partition the canonical surface",
            )
        from .periodic_assembly import validate_sasa_frame_evidence
        diagnostics = validate_sasa_frame_evidence(spatial)
        continuity = _mapping(spatial.get("continuity_validation"))
        if diagnostics.get("status") != "VALID":
            return _invalid(
                "SASA_SURFACE_PBC_SPLIT",
                "SASA surface spatial frame evidence is invalid or ambiguous",
                continuity=continuity, diagnostics=dict(diagnostics),
            )
        internal = str(spatial.get("internal_geometry_status") or "")
        if internal != "VALID":
            return _invalid(
                "SASA_COMPONENT_INTERNAL_GEOMETRY_CHANGED",
                "SASA assembly changed a component's internal geometry",
            )
        compactness = SASASurfaceCompactnessValidator().validate({
            "analysis": "sasa", "parameters": {
                **parameters, "sasa_assembly": spatial,
            },
        })
        if compactness.status is not AnalysisStatus.SUCCESS:
            if compactness.code == "SASA_COMPONENT_NOT_TRANSLATION_COHERENT":
                return _invalid(
                    compactness.code,
                    compactness.message,
                    compactness=compactness.to_dict(),
                )
            return _invalid(
                "SASA_SURFACE_GEOMETRY_INVALID",
                "SASA final coordinates are not compactly assembled or do not match image evidence",
                compactness=compactness.to_dict(),
            )
        return _pass("SASA surface membership and per-frame periodic assembly are verified")


def _representative_contact_check(output: Any, component: Mapping[str, Any], anchor_indices: Any, box: Any) -> dict[str, Any]:
    """Compare actual atom contacts over exact lattice images, not COG distances.

    At most 8 component atoms and 128 evenly spaced heavy anchor atoms are
    used.  The statistic is explicitly a representative-contact heuristic,
    not an exhaustive biological contact or binding-site assignment.  For
    this subset, min over atom pairs and min over lattice shifts commute, so
    exact pairwise minimum images also find combined/multiple-cell shifts.
    """
    import numpy as np
    from .periodic_assembly import SASA_CONTACT_VALIDATION_POLICY, _minimum_image

    def heavy_or_all(indices: list[int]) -> list[int]:
        heavy = []
        for index in indices:
            atom = output.atoms[index]
            element = str(getattr(atom, "element", "") or "").upper()
            name = str(getattr(atom, "name", "") or "").upper()
            if element not in {"H", "D"} and not name.startswith(("H", "D")):
                heavy.append(index)
        return heavy or indices

    members = [int(index) - 1 for index in component["atom_indices"]]
    explicit = component.get("representative_atom_indices")
    component_reps = [int(index) - 1 for index in explicit] if explicit else heavy_or_all(members)
    if not component_reps or not set(component_reps) <= set(members):
        raise ValueError("SASA representative atom metadata is outside its component or empty")
    component_reps = component_reps[:8]
    anchor_candidates = heavy_or_all([int(index) for index in anchor_indices])
    anchor_reps = [anchor_candidates[index] for index in np.linspace(
        0, len(anchor_candidates) - 1, min(128, len(anchor_candidates)), dtype=int,
    )]
    positions = np.asarray(output.atoms.positions, dtype=np.float64)
    deltas = positions[component_reps, None, :] - positions[None, anchor_reps, :]
    chosen = float(np.min(np.linalg.norm(deltas, axis=-1)))
    tolerance = np.finfo(np.float32).eps * max(1.0, float(np.linalg.norm(box, ord=2))) * 256.0
    best = math.inf
    best_shifts: set[tuple[int, ...]] = set()
    tied = False
    for delta in deltas.reshape(-1, 3):
        nearest, shift, tie = _minimum_image(delta, box)
        distance = float(np.linalg.norm(nearest))
        shift_key = tuple(int(value) for value in shift)
        if distance < best - tolerance:
            best, best_shifts, tied = distance, {shift_key}, tie
        elif abs(distance - best) <= tolerance:
            best = min(best, distance)
            best_shifts.add(shift_key)
            tied = tied or tie
    improvement = chosen - best
    uncertain = tied or len(best_shifts) > 1 or any(shift != (0, 0, 0) for shift in best_shifts)
    return {
        "status": "INVALID" if improvement > 0.5 + tolerance else ("INSUFFICIENT_DATA" if uncertain else "VALID"),
        "policy": SASA_CONTACT_VALIDATION_POLICY,
        "heuristic": True,
        "component_representative_atom_indices": [index + 1 for index in component_reps],
        "anchor_representative_atom_indices": [index + 1 for index in anchor_reps],
        "anchor_heavy_or_fallback_atom_count": len(anchor_candidates),
        "distance_checks": len(component_reps) * len(anchor_reps),
        "chosen_minimum_contact_distance_angstrom": chosen,
        "best_periodic_contact_distance_angstrom": best,
        "best_lattice_shifts": [list(shift) for shift in sorted(best_shifts)],
        "lattice_tie": tied,
        "clear_improvement_threshold_angstrom": 0.5,
    }


class SASASurfaceCompactnessValidator:
    """Reopen a materialized SASA trajectory and verify final coordinates."""

    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        parameters = _mapping(data.get("parameters")) or data
        spatial = _mapping(parameters.get("sasa_assembly") or parameters.get("sasa_spatial_definition"))
        if spatial.get("trajectory_role") != "SASAAnalysisTrajectory":
            return _invalid(
                "SASA_SURFACE_GEOMETRY_INVALID",
                "SASA compactness evidence has a role/trajectory identity mismatch",
            )
        path_text = str(spatial.get("path") or parameters.get("sasa_analysis_trajectory") or "")
        topology_text = str(
            spatial.get("topology_path") or parameters.get("trajectory_topology")
            or parameters.get("topology") or ""
        )
        if not path_text or not topology_text:
            return _invalid(
                "SASA_SURFACE_GEOMETRY_INVALID",
                "SASA final-coordinate output or topology evidence is missing",
            )
        from pathlib import Path
        output_path, topology_path = Path(path_text), Path(topology_text)
        if not output_path.exists() or not topology_path.exists():
            return _invalid(
                "SASA_SURFACE_GEOMETRY_INVALID",
                "SASA final-coordinate output or topology cannot be reopened",
                path=str(output_path), topology_path=str(topology_path),
            )
        recorded_topology_hash = str(spatial.get("topology_sha256") or "")
        if not recorded_topology_hash:
            return _invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA topology identity hash is missing")
        from hashlib import sha256
        topology_digest = sha256()
        with topology_path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                topology_digest.update(block)
        if topology_digest.hexdigest() != recorded_topology_hash:
            return _invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA topology bytes differ from recorded evidence")
        recorded_hash = str(spatial.get("sha256") or "")
        recorded_mtime = spatial.get("file_mtime_ns")
        if recorded_mtime is not None:
            try:
                if int(output_path.stat().st_mtime_ns) != int(recorded_mtime):
                    return _invalid(
                        "SASA_SURFACE_GEOMETRY_INVALID",
                        "SASA final-coordinate output was rewritten after evidence was recorded",
                    )
            except OSError:
                return _invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA final-coordinate output metadata is unavailable")
        if recorded_hash:
            from hashlib import sha256
            digest = sha256()
            with output_path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != recorded_hash:
                return _invalid(
                    "SASA_SURFACE_GEOMETRY_INVALID",
                    "SASA final-coordinate output bytes differ from recorded evidence",
                )
        try:
            import numpy as np
            import MDAnalysis as mda
            from .periodic_assembly import _minimum_image

            output = mda.Universe(str(topology_path), str(output_path))
            source = None
            def finish(result: ScientificValidationResult) -> ScientificValidationResult:
                for universe in (source, output):
                    if universe is not None:
                        try:
                            universe.trajectory.close()
                        except Exception:
                            pass
                return result
            n_atoms = int(output.atoms.n_atoms)
            if spatial.get("atom_count") is None:
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA output atom-count evidence is missing"))
            expected_count = int(spatial.get("atom_count"))
            if n_atoms != expected_count:
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA output atom count differs from evidence", expected=expected_count, actual=n_atoms))
            expected_identity = str(spatial.get("atom_identity_sha256") or "")
            if not expected_identity:
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA ordered atom identity evidence is missing"))
            from .periodic_assembly import _atom_identity_hash
            if _atom_identity_hash(output) != expected_identity:
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA output topology atom identity/order differs from evidence"))
            anchors = list(spatial.get("anchor_components") or ())
            components = list(spatial.get("components") or ())
            if not anchors or any(not item.get("atom_indices") for item in [*anchors, *components]):
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA component atom membership is missing from evidence"))
            all_component_indices: list[int] = []
            for item in [*anchors, *components]:
                raw_indices = item.get("atom_indices")
                if not isinstance(raw_indices, Sequence) or isinstance(raw_indices, (str, bytes)):
                    return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA component atom membership is malformed"))
                try:
                    parsed = [int(index) for index in raw_indices]
                except (TypeError, ValueError):
                    return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA component atom membership is non-numeric"))
                if not parsed or any(index < 1 or index > n_atoms for index in parsed) or len(set(parsed)) != len(parsed):
                    return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA component atom indices are outside the one-based topology range or duplicated"))
                if item.get("atom_count") is not None and int(item.get("atom_count")) != len(parsed):
                    return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA component atom count differs from its ordered membership"))
                all_component_indices.extend(parsed)
            if len(set(all_component_indices)) != len(all_component_indices):
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA component memberships overlap"))
            raw_surface = spatial.get("surface_atom_indices")
            if not isinstance(raw_surface, Sequence) or isinstance(raw_surface, (str, bytes)) or not raw_surface:
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA surface atom membership is missing"))
            try:
                surface_members = [int(index) for index in raw_surface]
            except (TypeError, ValueError):
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA surface atom membership is non-numeric"))
            if any(index < 1 or index > n_atoms for index in surface_members) or len(set(surface_members)) != len(surface_members):
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA surface atom indices are outside the one-based topology range or duplicated"))
            if set(surface_members) != set(all_component_indices):
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA components do not exactly partition the SASA surface"))
            frame_records = spatial.get("frame_evidence")
            if not isinstance(frame_records, Sequence) or isinstance(frame_records, (str, bytes)):
                # Older V11 records may only retain component-keyed evidence.
                frame_records = []
                by_component = _mapping(spatial.get("component_frame_evidence"))
                frame_count = int(_mapping(spatial.get("time_evidence")).get("frame_count") or 0)
                for frame in range(frame_count):
                    record = {"frame": frame, "components": {}}
                    for component in components:
                        values = by_component.get(str(component.get("component_id"))) or ()
                        if frame < len(values):
                            record["components"][str(component.get("component_id"))] = values[frame]
                    frame_records.append(record)
            if len(frame_records) != len(output.trajectory):
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA output frame count differs from evidence", expected=len(frame_records), actual=len(output.trajectory)))
            anchor_indices = np.asarray(sorted({int(index) for item in anchors for index in item.get("atom_indices", ())}), dtype=np.int64) - 1
            if np.any(anchor_indices < 0) or np.any(anchor_indices >= n_atoms):
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA anchor atom membership is outside output"))
            source_path = Path(str(spatial.get("source_path") or ""))
            recorded_source_hash = str(spatial.get("source_sha256") or "")
            if not source_path.exists() or not recorded_source_hash:
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA source trajectory path or content hash evidence is missing"))
            from hashlib import sha256
            source_digest = sha256()
            with source_path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    source_digest.update(block)
            if source_digest.hexdigest() != recorded_source_hash:
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA source trajectory bytes differ from recorded evidence"))
            try:
                source = mda.Universe(str(topology_path), str(source_path))
            except Exception as exc:
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA source trajectory cannot be reopened", error=str(exc)))
            surface_indices = np.asarray(surface_members, dtype=np.int64) - 1
            surface_set = set(int(index) for index in surface_indices)
            topology_evidence = _mapping(spatial.get("component_topology_validation"))
            if not topology_evidence:
                return finish(_invalid("SASA_COMPONENT_NOT_TRANSLATION_COHERENT", "SASA component topology evidence is missing"))
            if topology_evidence.get("status") != "VALID":
                return finish(_invalid("SASA_COMPONENT_NOT_TRANSLATION_COHERENT", str(topology_evidence.get("reason") or "SASA component topology is not translation coherent"), topology_evidence=dict(topology_evidence)))
            if spatial.get("source_frame_count") is None:
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA source frame-count evidence is missing"))
            max_error = 0.0
            representative: dict[str, Any] = {}
            source_frame_count = len(source.trajectory)
            output_frame_count = len(output.trajectory)
            if source_frame_count != output_frame_count or int(spatial.get("source_frame_count")) != source_frame_count:
                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA source trajectory is shorter than or differs from output", source_frames=source_frame_count, output_frames=output_frame_count))
            time_bound = np.finfo(np.float32).eps * max(1.0, max((abs(float(item.get("time_ps", 0.0))) for item in frame_records), default=0.0)) * 128.0
            for frame_number, expected_frame in enumerate(frame_records):
                timestep = output.trajectory[frame_number]
                actual_time = float(timestep.time)
                if "time_ps" not in expected_frame:
                    return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA timestamp evidence is missing", frame=frame_number))
                expected_time = float(expected_frame.get("time_ps"))
                if not math.isfinite(actual_time) or not math.isfinite(expected_time) or abs(actual_time - expected_time) > time_bound:
                    return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA output timestamp differs from evidence", frame=frame_number))
                box = np.asarray(timestep.triclinic_dimensions, dtype=np.float64)
                expected_box = np.asarray(expected_frame.get("box_vectors_angstrom"), dtype=np.float64)
                if box.shape != (3, 3) or expected_box.shape != (3, 3) or not np.all(np.isfinite(box)):
                    return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA output box evidence is missing or invalid", frame=frame_number))
                box_bound = np.finfo(np.float32).eps * max(1.0, float(np.max(np.abs(expected_box)))) * 128.0
                if not np.allclose(box, expected_box, rtol=0.0, atol=box_bound):
                    return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA output box differs from evidence", frame=frame_number))
                anchor_center = np.asarray(output.atoms.positions, dtype=np.float64)[anchor_indices].mean(axis=0)
                if source is not None and frame_number < len(source.trajectory) and surface_set:
                    # The assembled writer only translates SASA surface atoms;
                    # all other coordinates must remain byte-for-byte
                    # equivalent (within trajectory precision).  This also
                    # catches tampering of a non-surface atom in the final
                    # output, even though it is not part of a component image.
                    outside = np.asarray(sorted(set(range(n_atoms)) - surface_set), dtype=np.int64)
                    if outside.size:
                        source_positions = np.asarray(source.trajectory[frame_number].positions, dtype=np.float64)[outside]
                        output_positions = np.asarray(output.atoms.positions, dtype=np.float64)[outside]
                        if not np.allclose(source_positions, output_positions, rtol=0.0, atol=2e-3):
                            return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA output contains tampered non-surface coordinates", frame=frame_number))
                expected_components = _mapping(expected_frame.get("components"))
                for component in components:
                    component_id = str(component.get("component_id") or "")
                    indices = np.asarray([int(index) for index in component.get("atom_indices", ())], dtype=np.int64) - 1
                    details = _mapping(expected_components.get(component_id))
                    if not details:
                        values = _mapping(spatial.get("component_frame_evidence")).get(component_id) or ()
                        details = _mapping(values[frame_number]) if frame_number < len(values) else {}
                    expected_image = np.asarray(details.get("imaged_relative_center_angstrom"), dtype=np.float64)
                    if expected_image.shape != (3,) or not np.all(np.isfinite(expected_image)):
                        return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA component image evidence is incomplete", frame=frame_number, component_id=component_id))
                    final_center = np.asarray(output.atoms.positions, dtype=np.float64)[indices].mean(axis=0)
                    displacement = final_center - anchor_center
                    tolerance = np.finfo(np.float32).eps * max(1.0, float(np.linalg.norm(box, ord=2)), float(np.linalg.norm(expected_image))) * 256.0
                    error = float(np.linalg.norm(displacement - expected_image))
                    max_error = max(max_error, error)
                    if not np.allclose(displacement, expected_image, rtol=0.0, atol=tolerance):
                        return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA final component coordinates differ from image evidence", frame=frame_number, component_id=component_id, displacement=displacement.tolist(), expected=expected_image.tolist()))
                    nearest, _shift, tie = _minimum_image(displacement, box)
                    if tie or not np.allclose(nearest, expected_image, rtol=0.0, atol=tolerance):
                        return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA final component image is ambiguous or not nearest", frame=frame_number, component_id=component_id))
                    raw = details.get("raw_relative_center_angstrom")
                    expected_shift = details.get("lattice_shift")
                    if raw is None or expected_shift is None:
                        return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA lattice image evidence is incomplete", frame=frame_number, component_id=component_id))
                    raw_vector = np.asarray(raw, dtype=np.float64)
                    shift = np.asarray(expected_shift, dtype=np.int64)
                    if raw_vector.shape != (3,) or shift.shape != (3,) or not np.all(np.isfinite(raw_vector)):
                        return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA lattice image evidence is malformed", frame=frame_number, component_id=component_id))
                    recomputed, recomputed_shift, raw_tie = _minimum_image(raw_vector, box)
                    if raw_tie or not np.allclose(recomputed, expected_image, rtol=0.0, atol=tolerance) or not np.array_equal(recomputed_shift, shift):
                        return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA lattice image representation differs from evidence", frame=frame_number, component_id=component_id))
                    if source is not None:
                        source_positions = np.asarray(source.trajectory[frame_number].positions, dtype=np.float64)[indices]
                        output_positions = np.asarray(output.atoms.positions, dtype=np.float64)[indices]
                        translations = output_positions - source_positions
                        # A common translation preserves every internal pair
                        # vector without an all-component quadratic scan.
                        if float(np.max(np.abs(translations - translations[:1]))) > 2e-3:
                            return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA component atoms require different image translations", frame=frame_number, component_id=component_id))
                        if 1 < len(indices) <= 64:
                            # Retain the existing small-component distance
                            # tolerance as well as translation coherence.
                            source_distances = np.linalg.norm(source_positions[:, None, :] - source_positions[None, :, :], axis=-1)
                            output_distances = np.linalg.norm(output_positions[:, None, :] - output_positions[None, :, :], axis=-1)
                            if not np.allclose(source_distances, output_distances, rtol=0.0, atol=2e-3):
                                return finish(_invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA component internal geometry differs in final output", frame=frame_number, component_id=component_id))
                    contact = _representative_contact_check(output, component, anchor_indices, box)
                    contact.update(frame=frame_number, atom_count=int(len(indices)))
                    if contact["status"] == "INVALID":
                        return finish(_invalid(
                            "SASA_SURFACE_GEOMETRY_INVALID", "SASA chosen image has a clearly worse representative atom contact than an alternative lattice image",
                            frame=frame_number, component_id=component_id, representative_geometry={component_id: contact},
                        ))
                    # Preserve uncertainty from any frame; a later clear frame
                    # must not overwrite an earlier inconclusive contact gate.
                    previous = representative.get(component_id, {})
                    if previous.get("status") != "INSUFFICIENT_DATA":
                        representative[component_id] = contact
            if source is not None:
                source.trajectory.close()
            output.trajectory.close()
            if source is None:
                return _suspect("SASA_SURFACE_COMPACTNESS_EVIDENCE_INSUFFICIENT", "SASA source trajectory is unavailable for per-atom and representative image checks", representative_geometry=representative)
            if any(item.get("status") == "INSUFFICIENT_DATA" for item in representative.values()):
                return _suspect("SASA_SURFACE_COMPACTNESS_EVIDENCE_INSUFFICIENT", "SASA representative geometry evidence is insufficient for bounded alternative-image checks", representative_geometry=representative)
            return ScientificValidationResult(
                AnalysisStatus.SUCCESS, "SASA_SURFACE_SPATIALLY_ASSEMBLED",
                "SASA final coordinates, image mapping, boxes and component geometry are verified",
                {"max_coordinate_error_angstrom": max_error, "representative_geometry": representative},
            )
        except Exception as exc:
            for universe in (locals().get("source"), locals().get("output")):
                if universe is not None:
                    try:
                        universe.trajectory.close()
                    except Exception:
                        pass
            return _invalid("SASA_SURFACE_GEOMETRY_INVALID", "SASA final-coordinate validation failed", error=str(exc))


class LigandPeriodicImageValidator:
    """Check receptor-relative ligand trajectory lineage and frame image mapping."""

    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        parameters = _mapping(data.get("parameters")) or data
        code = (
            "LIGAND_POSITIONAL_RMSF_PBC_INVALID"
            if str(data.get("analysis") or "").casefold() == "rmsf"
            else "LIGAND_POSE_RMSD_PBC_INVALID"
        )
        definition = _mapping(parameters.get("ligand_image_definition"))
        if not definition:
            return _invalid(
                code,
                "Receptor-relative periodic image definition is absent",
            )
        anchor_code = str(definition.get("anchor_validation_code") or definition.get("upstream_image_code") or definition.get("code") or "")
        if anchor_code == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED":
            return _invalid(
                anchor_code, "Multi-chain receptor geometry does not verify the ligand anchor",
                definition=definition,
            )
        if definition.get("status") != "VALID" and not _mapping(definition.get("temporal_unwrap_assessment")):
            return _invalid(
                code, "Receptor-relative ligand trajectory is not scientifically resolved",
                definition=definition,
            )
        from .periodic_assembly import ligand_temporal_assessment_error, validate_frame_image_diagnostics
        assessment_error = ligand_temporal_assessment_error(definition)
        if assessment_error is not None:
            return _invalid(
                "LIGAND_TEMPORAL_ASSESSMENT_INVALID",
                assessment_error,
                definition=definition,
            )
        assessment = _mapping(definition.get("temporal_unwrap_assessment"))
        assessment_status = str(assessment["status"])
        if assessment_status == "AMBIGUOUS":
            return _invalid(
                "LIGAND_TEMPORAL_IMAGE_AMBIGUOUS",
                "An exact lattice-image tie makes the temporal branch ambiguous",
                assessment=dict(assessment),
            )
        if assessment_status == "INVALID":
            return _invalid(
                "LIGAND_TEMPORAL_ASSESSMENT_INVALID",
                "Ligand temporal continuity evidence is invalid or incomplete",
                assessment=dict(assessment),
            )
        if (
            definition.get("status") != "VALID"
            or definition.get("trajectory_role") != "ReceptorRelativeLigandTrajectory"
            or definition.get("pocket_tether") is not False
            or not definition.get("image_anchor")
            or not definition.get("mapping_policy")
        ):
            return _invalid(
                code,
                "Receptor-relative ligand trajectory is not scientifically resolved",
                definition=definition,
            )
        if (
            parameters.get("trajectory_role") != "ReceptorRelativeLigandTrajectory"
            or parameters.get("trajectory_sha256") != definition.get("sha256")
            or not definition.get("sha256")
            or not definition.get("path")
            or definition.get("parent_role") != "geometry"
            or definition.get("parent_sha256") != parameters.get("trajectory_parent_sha256")
        ):
            return _invalid(
                code,
                "The analyzed ligand trajectory does not match its imaged trajectory identity",
            )
        continuity = _mapping(definition.get("continuity_validation"))
        image_diagnostics = validate_frame_image_diagnostics(definition)
        if image_diagnostics.get("status") != "VALID":
            return _invalid(
                code,
                "Ligand image trajectory contains ambiguous or invalid periodic mapping",
                continuity=continuity, diagnostics=dict(image_diagnostics),
            )
        if len(assessment["minimum_image_step"]["per_frame"]) != len(continuity.get("jump_diagnostics") or []):
            return _invalid(
                "LIGAND_TEMPORAL_ASSESSMENT_INVALID",
                "Temporal step evidence does not cover the validated frame image diagnostics",
            )
        if assessment_status == "SUSPECT":
            return _suspect(
                "LIGAND_TEMPORAL_ALIAS_RISK",
                "Receptor-relative ligand trajectory has unresolved temporal branch uncertainty",
                assessment=dict(assessment),
            )
        return _pass(
            "Ligand coordinates use a receptor-relative, untethered periodic image under the nearest-image temporal-continuity assumption",
            assessment=dict(assessment),
        )


class SelectionIdentityValidator:
    """Verify report selection identity against the exact run-owned NDX."""

    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        from .selection_identity import validate_selection_identity

        data = _mapping(evidence)
        result = validate_selection_identity(data)
        if result.get("status") != "VALID":
            return _invalid(
                "SELECTION_IDENTITY_MISMATCH",
                str(result.get("reason") or "reported selection identity differs from actual NDX membership"),
                identity=dict(result),
            )
        return _pass("Selection semantic type and membership hash match the actual NDX")


class SASAScientificValidator(SASASurfaceScientificValidator):
    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        surface_validation = super().validate(evidence)
        if surface_validation.status is not AnalysisStatus.SUCCESS:
            return surface_validation
        data = _mapping(evidence)
        validation = _mapping(data.get("scientific_validation"))
        if str(validation.get("code") or "") == "SASA_RESULT_SUSPECT":
            return _suspect("SASA_RESULT_SUSPECT", "GROMACS reported missing or guessed Van der Waals radii")
        return surface_validation


class HbondScientificValidator:
    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        parameters = _mapping(data.get("parameters")) or data
        backend = str(parameters.get("backend") or parameters.get("implementation") or "")
        year = _version_year(parameters.get("gromacs_version"))
        pbc_validation = MetricPBCScientificValidator().validate({
            "analysis": "hbond", "parameters": parameters,
        })
        if pbc_validation.status is AnalysisStatus.INVALID:
            return pbc_validation
        if parameters.get("semantic_fallback") is True:
            return _suspect(
                "HBOND_BACKEND_SEMANTICS_WARNING",
                "Modern and legacy GROMACS H-bond implementations disagreed; legacy fallback succeeded",
                initial_backend=parameters.get("initial_backend"),
                initial_failure_reason=parameters.get("initial_failure_reason"),
                fallback_backend=backend,
            )
        if pbc_validation.status is AnalysisStatus.SUSPECT:
            return pbc_validation
        geometry = _mapping(parameters.get("effective_geometry"))
        if (
            backend not in {"", "unprobed", "unavailable"}
            and geometry.get("resolved") is not True
        ):
            return _suspect(
                "HBOND_DEFINITION_UNRESOLVED",
                "H-bond backend was selected but its effective geometry/selection semantics were not resolved",
                backend=backend,
                effective_geometry=dict(geometry),
            )
        if (
            backend in {"modern-selection", "legacy-gmx-hbond", "legacy-subcommand"}
            and parameters.get("geometry_flags_explicit") is not True
        ):
            return _suspect(
                "HBOND_DEFINITION_NOT_FROZEN",
                "H-bond geometry was discovered but could not be fully frozen into explicit command flags",
                backend=backend,
                effective_geometry=dict(geometry),
                attempted_geometry_flags=parameters.get("geometry_flags"),
            )
        if backend == "modern-selection" and year is not None and year < 2024:
            return _invalid("HBOND_BACKEND_INCOMPATIBLE", "Modern selection H-bond backend was selected for a pre-2024 GROMACS build")
        if backend == "legacy-gmx-hbond" and year is not None and year >= 2024:
            return _suspect("HBOND_BACKEND_SEMANTICS_WARNING", "Legacy gmx hbond semantics were selected for a modern GROMACS build")
        if backend in {"", "unprobed"}:
            return _suspect("HBOND_BACKEND_UNVERIFIED", "H-bond backend was not established from version and help capability")
        return _pass("H-bond backend and geometry provenance are recorded", backend=backend)


class PCAScientificValidator:
    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        parameters = _mapping(data.get("parameters")) or data
        # Production provenance stores the realized argv alongside the
        # scientific parameters.  Accept the older top-level layout too, but
        # never validate against an empty synthetic command when realized
        # command evidence is present under ``parameters``.
        actual = _mapping(data.get("actual_command") or parameters.get("actual_command"))
        subcommand = str(actual.get("subcommand") or "").casefold()
        expected_mwa = bool(parameters.get("mass_weighted", False))
        actual_mwa = bool(actual.get("mass_weighted", parameters.get("mwa_flag") == "-mwa"))
        argv = tuple(str(item) for item in (actual.get("argv") or ()))
        if argv:
            argv_mwa = "-mwa" in argv
            if argv_mwa != actual_mwa:
                return _invalid(
                    "PCA_COMMAND_PROVENANCE_MISMATCH",
                    "PCA provenance mass-weighting state does not match actual argv",
                    argv_mwa=argv_mwa,
                    recorded_mwa=actual_mwa,
                )
        if expected_mwa != actual_mwa:
            return _invalid("PCA_MASS_WEIGHTING_MISMATCH", "PCA actual -mwa state differs from provenance")
        expected_pbc = (
            parameters.get("covariance_pbc_flag", parameters.get("pbc_flag"))
            if subcommand == "covar" else
            parameters.get("projection_pbc_flag", parameters.get("pbc_flag"))
        )
        actual_pbc = actual.get("pbc_flag", expected_pbc)
        if expected_pbc != actual_pbc:
            return _invalid("PCA_PBC_FLAG_MISMATCH", "PCA actual PBC flag differs from provenance")
        expected_fit = tuple((
            parameters.get("tool_fit_flag")
            if subcommand == "covar" else
            parameters.get("projection_fit_flag", parameters.get("tool_fit_flag"))
        ) or ())
        actual_fit = tuple(actual.get("fit_flag", expected_fit) or ())
        if argv and expected_fit and not all(str(flag) in argv for flag in expected_fit):
            return _invalid(
                "PCA_COMMAND_PROVENANCE_MISMATCH",
                "PCA provenance fit flag is absent from actual argv",
                expected_fit=list(expected_fit),
                argv=list(argv),
            )
        if argv and actual_pbc and str(actual_pbc) not in argv:
            return _invalid(
                "PCA_COMMAND_PROVENANCE_MISMATCH",
                "PCA provenance PBC flag is absent from actual argv",
                expected_pbc=actual_pbc,
                argv=list(argv),
            )
        if expected_fit != actual_fit:
            return _invalid(
                "PCA_FIT_FLAG_MISMATCH",
                "PCA actual fitting flag differs from provenance",
            )
        diagnostics = _mapping(parameters.get("diagnostics") or data.get("diagnostics"))
        # The diagnostics object is the single source of truth for convergence
        # quality.  Older summaries only contain the explained-variance value;
        # retain that check as a compatibility fallback, but never treat a
        # missing diagnostic as evidence of convergence.
        assessment = diagnostics.get("PCAConfidenceAssessment")
        if isinstance(assessment, Mapping):
            level = str(assessment.get("level") or assessment.get("confidence") or "").upper()
            reasons = list(assessment.get("reasons") or ())
        else:
            level = str(
                diagnostics.get("confidence_assessment")
                or diagnostics.get("pca_confidence")
                or ""
            ).upper()
            reasons = list(diagnostics.get("confidence_reasons") or ())
        if level == "LOW":
            return _suspect(
                "PCA_LOW_CONFIDENCE",
                "PCA convergence diagnostics indicate low confidence",
                confidence_assessment=level,
                reasons=reasons,
                diagnostics=dict(diagnostics),
            )
        if level == "INSUFFICIENT_DATA":
            return _suspect(
                "PCA_INSUFFICIENT_DATA",
                "PCA convergence diagnostics are insufficient for deterministic interpretation",
                confidence_assessment=level,
                reasons=reasons,
                diagnostics=dict(diagnostics),
            )
        pc12 = diagnostics.get("pc1_plus_pc2_variance")
        if pc12 is not None:
            try:
                if not math.isfinite(float(pc12)) or float(pc12) < 0.20:
                    return _suspect(
                        "PCA_LOW_CONFIDENCE",
                        "PCA PC1+PC2 variance is low for deterministic FEL interpretation",
                        pc1_plus_pc2_variance=pc12,
                    )
            except (TypeError, ValueError):
                return _suspect(
                    "PCA_LOW_CONFIDENCE",
                    "PCA explained-variance diagnostic is not numeric",
                )
        return _pass(
            "PCA mass weighting, fitting ownership, PBC policy and convergence evidence are recorded",
            confidence_assessment=level or "NOT_RECORDED",
        )


class XVGScientificValidator:
    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        diagnostics = _mapping(_mapping(evidence).get("diagnostics") or evidence)
        if diagnostics.get("nonfinite_values"):
            return _invalid("NONFINITE_XVG_VALUE", "XVG contains NaN or Inf values")
        if diagnostics.get("ragged_rows"):
            return _invalid("RAGGED_XVG_COLUMNS", "XVG contains rows with inconsistent column counts")
        if diagnostics.get("rejected_row_count"):
            return _suspect("MALFORMED_XVG_ROW", "XVG contains rejected scientific rows", rejected_row_count=diagnostics.get("rejected_row_count"))
        axis = str(diagnostics.get("time_axis_status") or "").upper()
        if axis in {"NON_MONOTONIC_TIME_AXIS", "DUPLICATE_TIMESTAMPS", "NONFINITE_TIME_AXIS"}:
            return _invalid("NON_MONOTONIC_TIME_AXIS", "XVG scientific time axis is not strictly increasing", time_axis_status=axis)
        return _pass("XVG rows and scientific time axis are valid")


class FELScientificValidator:
    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        if data.get("coordinate_time_axis_mismatch") or str(data.get("code") or "") == "COORDINATE_TIME_AXIS_MISMATCH":
            return _invalid("COORDINATE_TIME_AXIS_MISMATCH", "FEL coordinate files do not share matching timestamps")
        if data.get("low_confidence") or data.get("PCA_LOW_CONFIDENCE"):
            return _suspect("FEL_LOW_CONFIDENCE", "FEL depends on low-confidence PCA or sampling diagnostics")
        assessment = _mapping(data.get("PCAConfidenceAssessment"))
        level = str(
            assessment.get("level")
            or data.get("pca_confidence")
            or data.get("confidence_assessment")
            or ""
        ).upper()
        if level in {"LOW", "INSUFFICIENT_DATA"}:
            return _suspect(
                "FEL_LOW_CONFIDENCE",
                "FEL inherits a PCA confidence assessment that is not sufficient for deterministic interpretation",
                pca_confidence=level,
            )
        return _pass("FEL is a relative probability-derived landscape on sampled bins")


class ThermodynamicsScientificValidator:
    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        source = str(data.get("statistics_source") or "")
        accepted = {
            "gmx_energy_edr",
            "python_xvg_approximation",
            # Read-only compatibility for v0.6.17 records.  New code must use
            # gmx_energy_edr and provide the parsed evidence below.
            "gmx_energy_full_precision",
        }
        if source and source not in accepted:
            return _invalid(
                "THERMODYNAMICS_SOURCE_MISMATCH",
                "Thermodynamic statistics source is not recognized",
                statistics_source=source,
            )
        if source in {"gmx_energy_edr", "gmx_energy_full_precision"}:
            primary = _mapping(data.get("primary_statistics"))
            if source == "gmx_energy_edr" and not primary:
                return _invalid(
                    "THERMODYNAMICS_SOURCE_MISMATCH",
                    "EDR statistics are claimed without parsed gmx energy evidence",
                    statistics_source=source,
                )
            if source == "gmx_energy_edr":
                if not str(primary.get("raw_evidence") or "").strip():
                    return _invalid(
                        "THERMODYNAMICS_SOURCE_MISMATCH",
                        "EDR statistics lack the raw gmx energy row",
                    )
                expected_unit = str(
                    _mapping(data.get("parameters")).get("expected_unit") or ""
                ).strip().casefold()
                actual_unit = str(primary.get("unit") or "").strip().casefold()
                if (
                    primary.get("unit_source") == "gmx_energy_stdout"
                    and expected_unit
                    and actual_unit != expected_unit
                ):
                    return _invalid(
                        "THERMODYNAMICS_UNIT_MISMATCH",
                        "Parsed gmx energy unit differs from the requested term unit",
                        expected_unit=expected_unit,
                        parsed_unit=actual_unit,
                    )
            return _pass(
                "Primary thermodynamic statistics are linked to gmx energy/EDR evidence",
                statistics_source=source,
                primary_statistics=dict(primary),
            )
        if source == "python_xvg_approximation":
            return _suspect(
                "THERMODYNAMICS_XVG_APPROXIMATION",
                "Thermodynamic values are descriptive statistics from XVG, not EDR full-precision output",
                statistics_source=source,
            )
        return _suspect(
            "THERMODYNAMICS_SOURCE_UNVERIFIED",
            "Thermodynamic observable source is not recorded",
            statistics_source="not_recorded",
        )


class ContactScientificValidator:
    """Validate that contact labels match the atom basis actually executed."""

    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        parameters = _mapping(data.get("parameters")) or data
        pbc_validation = MetricPBCScientificValidator().validate({
            "metric": "contacts", "parameters": parameters,
        })
        if pbc_validation.status is not AnalysisStatus.SUCCESS:
            return pbc_validation
        basis = str(parameters.get("atom_basis") or data.get("atom_basis") or "").casefold()
        if basis in {"all_atom_fallback", "all-atom-fallback", "all_atom"}:
            return _suspect(
                "CONTACT_HEAVY_GROUP_UNAVAILABLE",
                "Contact analysis used an explicit all-atom fallback rather than heavy-atom groups",
                atom_basis=basis,
            )
        if basis not in {"heavy-atom", "heavy_atom", "heavy atoms"}:
            return _suspect(
                "CONTACT_ATOM_BASIS_UNVERIFIED",
                "Contact atom basis is missing or unsupported",
                atom_basis=basis or "not_recorded",
            )
        if parameters.get("heavy_groups_available") is False:
            return _suspect(
                "CONTACT_HEAVY_GROUP_UNAVAILABLE",
                "Heavy contact groups were unavailable",
                atom_basis=basis,
            )
        return _pass("Contact atom basis and cutoff are explicitly recorded", atom_basis=basis)


class MetricPBCScientificValidator:
    """Check trajectory role and periodic measurement against executed argv."""

    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        parameters = _mapping(data.get("parameters")) or data
        metric = str(data.get("analysis") or data.get("metric") or parameters.get("metric") or "")
        from .trajectory_roles import AnalysisTrajectoryRouter

        try:
            expected_role = (
                "geometry"
                if metric == "sasa" and parameters.get("observable_type") in {
                    "isolated_ligand_sasa", "isolated_receptor_sasa",
                }
                else AnalysisTrajectoryRouter(None, None).role_for(metric)
            )
        except ValueError:
            return _suspect("METRIC_PBC_POLICY_UNAVAILABLE", "Metric has no scientific trajectory policy", metric=metric)
        role = str(parameters.get("trajectory_role") or "")
        policy = _mapping(parameters.get("metric_pbc_policy"))
        command = _mapping(parameters.get("actual_command"))
        argv = [str(item) for item in (command.get("argv") or ())]
        if role != expected_role or str(policy.get("trajectory_role") or "") != expected_role:
            return _invalid(
                "CONTACT_PBC_DEFINITION_INVALID" if metric == "contacts" else "METRIC_PBC_DEFINITION_INVALID",
                "Actual trajectory role does not match the metric policy",
                metric=metric, trajectory_role=role, expected_role=expected_role,
            )
        if expected_role in {
            "geometry", "SASAAnalysisTrajectory", "ReceptorRelativeLigandTrajectory",
        }:
            if (
                metric == "hbond"
                and policy.get("measurement_pbc_policy") == "backend_intrinsic_unverified"
                and "-nopbc" not in argv
            ):
                return _suspect(
                    "HBOND_PBC_BACKEND_UNVERIFIED",
                    "Legacy H-bond periodic measurement is intrinsic to an unvalidated backend",
                    argv=argv,
                )
            if (
                parameters.get("minimum_image_pbc") is not True
                or policy.get("measurement_pbc_policy") != "enabled"
                or policy.get("minimum_image_policy") != "enabled"
                or "-nopbc" in argv
            ):
                return _invalid(
                    "CONTACT_PBC_DEFINITION_INVALID" if metric == "contacts" else "METRIC_PBC_DEFINITION_INVALID",
                    "Periodic minimum-image measurement is disabled or unverified",
                    metric=metric, argv=argv,
                )
        expected_flags = [str(item) for item in (policy.get("actual_flags") or ())]
        if any(flag not in argv for flag in expected_flags):
            return _invalid(
                "METRIC_PBC_COMMAND_MISMATCH",
                "Executed argv is missing a flag declared by MetricPBCPolicy",
                expected_flags=expected_flags, argv=argv,
            )
        if not argv:
            return _suspect("METRIC_PBC_COMMAND_UNVERIFIED", "Actual analysis argv is unavailable", metric=metric)
        if metric == "contacts" and "-pbc" not in argv:
            return _invalid(
                "CONTACT_PBC_DEFINITION_INVALID",
                "Generic contacts require an explicit -pbc measurement flag",
                argv=argv,
            )
        return _pass("Metric trajectory role and measurement PBC match actual argv", metric=metric)


class GyrationScientificValidator:
    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        parameters = _mapping(data.get("parameters")) or data
        backend = str(parameters.get("backend") or "")
        if backend in {"", "unprobed", "unavailable"}:
            return _suspect("GYRATE_BACKEND_UNVERIFIED", "Gyration backend was not verified from version/help capabilities")
        command = _mapping(parameters.get("actual_command"))
        selection_policy = str(parameters.get("selection_policy") or command.get("selection_policy") or "")
        if backend == "modern" and selection_policy != "modern-selection-framework":
            return _invalid("GYRATE_BACKEND_MISMATCH", "Modern gyrate backend lacks the modern selection command")
        if backend != "modern" and selection_policy == "modern-selection-framework":
            return _invalid("GYRATE_BACKEND_MISMATCH", "Legacy gyrate backend was recorded with modern selection semantics")
        return _pass("Gyration backend, selection policy and command are recorded", backend=backend)


class ClusteringScientificValidator:
    def validate(self, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
        data = _mapping(evidence)
        parameters = _mapping(data.get("parameters")) or data
        missing = [key for key in ("global_trajectory_alignment", "pairwise_rmsd_fitting", "pbc_behavior") if key not in parameters]
        if missing:
            return _suspect(
                "CLUSTERING_PROVENANCE_INCOMPLETE",
                "Clustering provenance does not separate preprocessing alignment from pairwise metric semantics",
                missing=missing,
            )
        return _pass("Clustering method, cutoff, alignment and pairwise metric semantics are recorded")


_VALIDATORS = {
    "trajectory": TrajectoryScientificValidator,
    "trajectory_role_provenance": TrajectoryRoleProvenanceValidator,
    "sampling": SamplingScientificValidator,
    "rmsd": RMSDScientificValidator,
    "sasa": SASAScientificValidator,
    "sasa_surface": SASASurfaceScientificValidator,
    "sasa_geometry": SASASurfaceGeometryValidator,
    "sasa_compactness": SASASurfaceCompactnessValidator,
    "component_whole": ComponentWholeValidator,
    "ligand_periodic_image": LigandPeriodicImageValidator,
    "hbond": HbondScientificValidator,
    "pca": PCAScientificValidator,
    "xvg": XVGScientificValidator,
    "fel": FELScientificValidator,
    "free_energy_landscape": FELScientificValidator,
    "thermodynamics": ThermodynamicsScientificValidator,
    "contacts": ContactScientificValidator,
    "distance": MetricPBCScientificValidator,
    "metric_pbc": MetricPBCScientificValidator,
    "selection_identity": SelectionIdentityValidator,
    "gyration": GyrationScientificValidator,
    "clustering": ClusteringScientificValidator,
}


def validate_scientific_evidence(kind: str, evidence: Mapping[str, Any] | None) -> ScientificValidationResult:
    """Run the named validator; unknown kinds pass without hiding evidence."""
    validator = _VALIDATORS.get(str(kind).casefold())
    if validator is None:
        return _pass(f"No specialized validator registered for {kind}")
    return validator().validate(evidence)


__all__ = [
    "ScientificValidationResult", "TrajectoryScientificValidator",
    "TrajectoryRoleProvenanceValidator",
    "SamplingScientificValidator", "RMSDScientificValidator",
    "SASAScientificValidator", "HbondScientificValidator",
    "PCAScientificValidator", "XVGScientificValidator",
    "FELScientificValidator", "ThermodynamicsScientificValidator",
    "ContactScientificValidator", "GyrationScientificValidator",
    "SelectionIdentityValidator",
    "SASASurfaceGeometryValidator", "LigandPeriodicImageValidator",
    "SASASurfaceCompactnessValidator",
    "ClusteringScientificValidator",
    "validate_scientific_evidence",
]
