"""Metric-specific periodic measurement and molecule reconstruction policy."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping

from .trajectory_roles import AnalysisTrajectoryRouter


@dataclass(frozen=True)
class MetricPBCPolicy:
    metric: str
    trajectory_role: str
    trajectory_reconstruction_owner: str
    molecule_reconstruction_policy: str
    measurement_pbc_policy: str
    minimum_image_policy: str
    tool_rmpbc_policy: str
    actual_flags: tuple[str, ...]
    scientific_rationale: str
    gromacs_version: str | None
    backend: str

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["actual_flags"] = list(self.actual_flags)
        return value


@dataclass(frozen=True)
class ContactDefinition:
    receptor_selection: str
    ligand_selection: str | tuple[str, ...]
    atom_basis: str
    distance_metric: str
    cutoff_nm: float
    trajectory_role: str
    minimum_image_pbc: bool
    gromacs_backend: str
    gromacs_version: str | None
    actual_command: Mapping[str, object]
    sampling_policy: Mapping[str, object]
    trajectory_sha256: str | None

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        if isinstance(self.ligand_selection, tuple):
            value["ligand_selection"] = list(self.ligand_selection)
        return value


def resolve_metric_pbc_policy(
    metric: str,
    subcommand: str,
    features: Mapping[str, Any] | None,
    *,
    trajectory_role: str | None = None,
) -> MetricPBCPolicy:
    """Resolve PBC and rmpbc independently from this backend's probed help."""

    feature_map = dict(features or {})
    metric_name = str(metric)
    command_name = str(subcommand)
    role = trajectory_role or AnalysisTrajectoryRouter(geometry=None, aligned=None).role_for(metric_name)
    version = str(feature_map.get("gromacs_version") or "") or None
    backend = (
        "legacy-subcommand" if command_name == "hbond-legacy"
        else str(feature_map.get("hbond_backend") or command_name)
        if metric_name == "hbond" else command_name
    )
    all_boolean = feature_map.get("boolean_options")
    by_command = (
        dict(all_boolean.get(command_name) or {})
        if isinstance(all_boolean, Mapping) else {}
    )
    pbc = dict(by_command.get("pbc") or {})
    rmpbc = dict(by_command.get("rmpbc") or {})

    if role == "aligned":
        return MetricPBCPolicy(
            metric_name, role, "AutoGMX canonical upstream reconstruction",
            "upstream", "not_applicable", "not_applicable",
            "metric-specific aligned-coordinate capability policy", (),
            "Global rotation/translation alignment owns this coordinate observable",
            version, backend,
        )

    if metric_name == "contacts" and command_name == "mindist":
        # ``mindist -pbc`` measures periodic minimum-image contacts and is
        # independent of the separate molecule-reconstruction option.
        return MetricPBCPolicy(
            metric_name, role, "AutoGMX canonical upstream reconstruction",
            "upstream", "enabled", "enabled", "not_exposed",
            ("-pbc",),
            "Measure minimum-image atom-pair contacts on geometry coordinates",
            version, backend,
        )

    if metric_name == "hbond" and (
        command_name == "hbond-legacy" or backend in {"legacy-gmx-hbond", "legacy-subcommand"}
    ):
        return MetricPBCPolicy(
            metric_name, role, "AutoGMX canonical upstream reconstruction",
            "upstream", "backend_intrinsic_unverified", "backend_intrinsic_unverified",
            "legacy backend intrinsic; no modern flag assumed", (),
            "Legacy H-bond periodicity requires version-specific real-tool evidence",
            version, backend,
        )

    if role not in {"geometry", "SASAAnalysisTrajectory", "ReceptorRelativeLigandTrajectory"}:
        return MetricPBCPolicy(
            metric_name, role, "AutoGMX canonical upstream reconstruction",
            "upstream", "unresolved", "unresolved", "not_exposed", (),
            "Metric role has no reviewed periodic measurement policy",
            version, backend,
        )

    flags: list[str] = []
    rmpbc_policy = "not_exposed"
    if rmpbc.get("toggle_supported") is True and rmpbc.get("negative_flag"):
        flags.append(str(rmpbc["negative_flag"]))
        rmpbc_policy = "disabled_after_upstream_reconstruction"
    elif rmpbc.get("default") is True:
        rmpbc_policy = "backend_default_enabled"

    if pbc.get("toggle_supported") is True and pbc.get("positive_flag"):
        flags.append(str(pbc["positive_flag"]))
        measurement = "enabled"
    elif pbc.get("default") is True:
        measurement = "enabled"
    else:
        measurement = "unresolved"

    return MetricPBCPolicy(
        metric_name, role, "AutoGMX canonical upstream reconstruction",
        "upstream", measurement, measurement, rmpbc_policy,
        tuple(flags),
        "Periodic measurement uses its explicitly routed, spatially continuous trajectory",
        version, backend,
    )
