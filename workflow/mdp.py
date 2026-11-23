"""Force-field-aware GROMACS MDP generation."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .config import nsteps


def _interval_steps(interval_ps: Any, timestep_fs: float) -> int:
    return max(1, nsteps(interval_ps, timestep_fs, default_unit="ps"))


def cutoff_block(forcefield: str) -> str:
    """Return conservative nonbonded settings for an FF family."""
    ff = forcefield.lower()
    if ff.startswith("charmm"):
        return """cutoff-scheme            = Verlet
nstlist                  = 20
rlist                    = 1.2
coulombtype              = PME
rcoulomb                 = 1.2
vdwtype                  = Cut-off
vdw-modifier             = Force-switch
rvdw-switch              = 1.0
rvdw                     = 1.2
DispCorr                  = no"""
    return """cutoff-scheme            = Verlet
nstlist                  = 20
rlist                    = 1.0
coulombtype              = PME
rcoulomb                 = 1.0
vdwtype                  = Cut-off
rvdw                     = 1.0
DispCorr                  = EnerPres"""


def _capability_mapping(
    config: Mapping[str, Any], capabilities: Mapping[str, Any] | None,
) -> Mapping[str, Any]:
    if capabilities is not None:
        return capabilities
    runtime = config.get("runtime", {})
    if isinstance(runtime, Mapping):
        stored = runtime.get("gromacs_capabilities", {})
        if isinstance(stored, Mapping):
            return stored
    return {}


def _workflow_protocol(config: Mapping[str, Any]) -> Mapping[str, Any]:
    workflow = config.get("workflow", {})
    if isinstance(workflow, Mapping):
        protocol = workflow.get("protocol", {})
        if isinstance(protocol, Mapping):
            return protocol
    return {}


def restraint_schedule(config: Mapping[str, Any]) -> list[float]:
    """Return the reviewed EM restraint schedule in GROMACS units."""
    protocol = _workflow_protocol(config)
    values = protocol.get("restraint_schedule_kj_mol_nm2")
    if isinstance(values, list) and values:
        return [float(value) for value in values]
    kcal = protocol.get("restraint_schedule_kcal_mol_a2")
    if isinstance(kcal, Mapping):
        start = float(kcal.get("start", 0))
        halvings = max(0, int(kcal.get("halvings", 0)))
        result = [start * 418.4 / (2 ** index) for index in range(halvings + 1)]
        final = float(kcal.get("final", 0)) * 418.4
        if not result or abs(result[-1] - final) > 1e-9:
            result.append(final)
        return result
    return [0.0]


def render_mdp(
    stage: str,
    config: Mapping[str, Any],
    capabilities: Mapping[str, Any] | None = None,
) -> str:
    """Render one annotated MDP file for ions, EM, NVT, NPT or production MD."""
    sim = config.get("simulation", {})
    ff = str(config.get("forcefield", {}).get("protein", "amber99sb-ildn"))
    dt_fs = float(sim.get("timestep_fs", 2.0))
    dt_ps = dt_fs / 1000.0
    temperature = float(sim.get("temperature_K", 300.0))
    pressure = float(sim.get("pressure_bar", 1.0))
    seed = int(sim.get("random_seed", -1))
    constraints = str(sim.get("constraints", "h-bonds"))
    capability_data = _capability_mapping(config, capabilities)
    cutoff = cutoff_block(ff)
    header = (
        "; AutoGMX generated file — review before production use\n"
        f"; Stage: {stage}; force field family: {ff}\n"
    )
    if stage in {"ions", "em", "em_restrained"}:
        steps = 500 if stage == "ions" else int(sim.get("minimization_steps", 50000))
        if stage == "em_restrained":
            steps = int(sim.get("restrained_minimization_steps", min(10000, steps)))
        # ions.tpr is only an input to genion.  A charged pre-neutralization
        # system with PME triggers an Ewald net-charge warning in GROMACS 2025,
        # which correctly blocks our maxwarn=0 policy.  Cut-off avoids that
        # inapplicable warning; all physical EM/NVT/NPT/MD stages retain PME.
        stage_cutoff = cutoff.replace("coulombtype              = PME", "coulombtype              = Cut-off") if stage == "ions" else cutoff
        emtol = float(sim.get("em_force_tolerance_kj_mol_nm", 1000.0))
        restraint = ""
        if stage == "em_restrained":
            force_constant = float(sim.get("current_position_restraint_k", 1000.0))
            restraint = (
                "define                    = -DPOSRES "
                f"-DAUTOGMX_POSRES_FC={force_constant:g}\n"
            )
        return header + f"""{restraint}integrator                = steep
nsteps                    = {steps}
emtol                     = {emtol:g}
emstep                    = 0.01
{stage_cutoff}
pbc                       = xyz
constraints               = none
"""

    durations = {
        "heating": (_workflow_protocol(config).get("heating", {}).get("duration_ps", 100), "ps"),
        "nvt": (sim.get("nvt_time_ps", 500), "ps"),
        "npt": (sim.get("npt_time_ps", 1000), "ps"),
        "md": (sim.get("production_time_ns", 100), "ns"),
    }
    duration, unit = durations[stage]
    steps = nsteps(duration, dt_fs, default_unit=unit)
    nstxout = _interval_steps(sim.get("trajectory_interval_ps", 10), dt_fs)
    nstenergy = _interval_steps(sim.get("energy_interval_ps", 2), dt_fs)
    heating = _workflow_protocol(config).get("heating", {})
    heating_enabled = bool(
        isinstance(heating, Mapping)
        and heating.get("enabled", False)
        and float(heating.get("duration_ps", 0) or 0) > 0
    )
    continuation = "no" if stage == "heating" or (stage == "nvt" and not heating_enabled) else "yes"
    gen_vel = "yes" if stage == "heating" or (stage == "nvt" and not heating_enabled) else "no"
    define = ""
    if stage in {"heating", "nvt", "npt"} and sim.get("position_restraints", True):
        define = "-DPOSRES"
    elif stage == "md" and sim.get("production_position_restraints", False):
        define = "-DPOSRES"
    pressure_policy = str(sim.get("equilibration_pressure_coupling", "auto")).lower()
    supports_c_rescale = bool(
        capability_data.get("mdp", {}).get("c_rescale", True)
        if isinstance(capability_data.get("mdp", {}), Mapping)
        else True
    )
    if stage in {"heating", "nvt"}:
        pcoupl = "no"
    elif stage == "npt":
        if pressure_policy == "auto":
            pcoupl = "C-rescale" if supports_c_rescale else "Berendsen"
        elif pressure_policy in {"c-rescale", "berendsen", "parrinello-rahman"}:
            pcoupl = {
                "c-rescale": "C-rescale",
                "berendsen": "Berendsen",
                "parrinello-rahman": "Parrinello-Rahman",
            }[pressure_policy]
        else:
            raise ValueError(f"Unsupported equilibration pressure coupling: {pressure_policy}")
    else:
        pcoupl = "Parrinello-Rahman"
    pcoupl_block = ""
    if pcoupl != "no":
        tau_p = 5.0 if stage == "npt" else 5.0
        restraint_scaling = "refcoord_scaling          = com\n" if stage == "npt" and define else ""
        system_type = str(config.get("environment", {}).get("system_type", "")).lower()
        semiisotropic = "membrane" in system_type
        pcoupltype = "semiisotropic" if semiisotropic else "isotropic"
        ref_pressure = f"{pressure:g} {pressure:g}" if semiisotropic else f"{pressure:g}"
        compressibility = "4.5e-5 4.5e-5" if semiisotropic else "4.5e-5"
        pcoupl_block = f"""pcoupl                    = {pcoupl}
pcoupltype                = {pcoupltype}
tau_p                     = {tau_p}
ref_p                     = {ref_pressure}
compressibility           = {compressibility}
{restraint_scaling}
"""
    mass_repartition = ""
    mass_factor = float(sim.get("mass_repartition_factor", 1.0) or 1.0)
    if mass_factor != 1.0:
        mass_repartition = f"mass-repartition-factor   = {mass_factor:g}\n"
    annealing_block = ""
    gen_temperature = temperature
    if stage == "heating":
        start_temperature = float(heating.get("start_K", 50))
        duration_ps = float(heating.get("duration_ps", 100))
        gen_temperature = start_temperature
        annealing_block = f"""annealing                 = single single
annealing-npoints         = 2 2
annealing-time            = 0 {duration_ps:g} 0 {duration_ps:g}
annealing-temp            = {start_temperature:g} {temperature:g} {start_temperature:g} {temperature:g}
"""
    return header + f"""define                    = {define}
integrator                = md
dt                        = {dt_ps:g}
nsteps                    = {steps}
continuation              = {continuation}
constraints               = {constraints}
{mass_repartition}constraint-algorithm      = lincs
lincs-iter                = 1
lincs-order               = 4
{cutoff}
pbc                       = xyz
tcoupl                    = V-rescale
tc-grps                   = Solute Solvent_and_ions
tau_t                     = 0.1 0.1
ref_t                     = {temperature:g} {temperature:g}
{pcoupl_block}{annealing_block}gen-vel                   = {gen_vel}
gen-temp                  = {gen_temperature:g}
gen-seed                  = {seed}
nstxout                   = 0
nstvout                   = 0
nstfout                   = 0
nstxout-compressed        = {nstxout}
compressed-x-precision    = 1000
nstenergy                 = {nstenergy}
nstlog                    = {nstenergy}
"""


def write_mdp_set(
    config: Mapping[str, Any],
    directory: Path,
    capabilities: Mapping[str, Any] | None = None,
) -> dict[str, Path]:
    """Write MDP files for the stages in the selected protocol."""
    directory.mkdir(parents=True, exist_ok=True)
    result: dict[str, Path] = {}
    heating = _workflow_protocol(config).get("heating", {})
    stages = ["ions", "em"]
    if isinstance(heating, Mapping) and heating.get("enabled", False):
        stages.append("heating")
    stages.extend(("nvt", "npt", "md"))
    for stage in stages:
        path = directory / f"{stage}.mdp"
        path.write_text(render_mdp(stage, config, capabilities), encoding="utf-8")
        result[stage] = path
    for index, force_constant in enumerate(
        value for value in restraint_schedule(config) if value > 0
    ):
        stage_config = dict(config)
        stage_config["simulation"] = dict(config.get("simulation", {}))
        stage_config["simulation"]["current_position_restraint_k"] = force_constant
        path = directory / f"em_restrained_{index + 1:02d}.mdp"
        path.write_text(
            render_mdp("em_restrained", stage_config, capabilities),
            encoding="utf-8",
        )
        result[f"em_restrained_{index + 1:02d}"] = path
    return result
