"""Scientific safety policy for GROMACS MD setup.

The policy is intentionally conservative.  It validates choices that can be
checked without running GROMACS and leaves system-specific scientific review
visible in generated reports instead of silently guessing.
"""

from __future__ import annotations

from typing import Any, Mapping

from .errors import ConfigurationError


def nonbonded_cutoff_nm(forcefield: str) -> float:
    """Return the largest cutoff used by AutoGMX's generated MDP template."""
    return 1.2 if str(forcefield).lower().startswith("charmm") else 1.0


def validate_md_policy(config: Mapping[str, Any]) -> None:
    """Reject scientifically unsafe MD combinations before file generation."""
    sim = config.get("simulation", {})
    box = config.get("box", {})
    forcefield = config.get("forcefield", {})
    timestep = float(sim.get("timestep_fs", 2.0))
    constraints = str(sim.get("constraints", "h-bonds")).lower()
    mass_factor = float(sim.get("mass_repartition_factor", 1.0) or 1.0)

    if timestep > 2.5:
        if mass_factor < 2.0:
            raise ConfigurationError(
                "A timestep above 2.5 fs requires explicit hydrogen mass repartitioning. "
                "Set simulation.mass_repartition_factor (normally 3) and review the force-field protocol; "
                "ordinary bond constraints alone do not justify 4 fs."
            )
        if constraints not in {"h-bonds", "all-bonds"}:
            raise ConfigurationError(
                "Hydrogen mass repartitioning with a timestep above 2.5 fs requires hydrogen-containing "
                "bonds to be constrained."
            )
    elif mass_factor != 1.0:
        raise ConfigurationError(
            "Hydrogen mass repartitioning is only enabled by the built-in workflow for timesteps above 2.5 fs."
        )

    if bool(sim.get("production_position_restraints", False)):
        reason = str(sim.get("production_restraint_reason") or "").strip()
        if not bool(sim.get("allow_production_restraints", False)) or len(reason) < 12:
            raise ConfigurationError(
                "Production position restraints require an explicit expert override and a scientific reason. "
                "Do not keep equilibration restraints active merely to stop a ligand from moving."
            )

    cutoff = nonbonded_cutoff_nm(str(forcefield.get("protein", "")))
    distance = float(box.get("distance_nm", 0.0))
    if distance < cutoff:
        reason = str(box.get("cutoff_override_reason") or "").strip()
        if not bool(box.get("allow_cutoff_override", False)) or len(reason) < 12:
            raise ConfigurationError(
                f"box.distance_nm={distance:g} is smaller than the generated MDP's largest cutoff "
                f"({cutoff:g} nm). Increase the box distance or provide an explicit expert override reason."
            )

    emtolerance = float(sim.get("em_force_tolerance_kj_mol_nm", 1000.0))
    if not 1.0 <= emtolerance <= 10000.0:
        raise ConfigurationError(
            "simulation.em_force_tolerance_kj_mol_nm must be between 1 and 10000 kJ mol^-1 nm^-1"
        )

