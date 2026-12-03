"""Concurrent WT-MetaD walkers with verified, file-based shared hills."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
import re
from threading import Barrier

from .errors import ValidationError
from .research_plumed import _check_thermostat, _plumed_kernel, _plumed_table, _structure_atoms, build_metadynamics
from .research_pulling import run_native_stage, validate_dynamics_mdp
from .system_builder import read_index_atom_groups


def _peer_hills(log, count):
    counts = [0] * count
    peer = None
    with log.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            source = re.search(r"Reading hills from .*?HILLS\.(\d+):", line)
            if source is not None:
                peer = int(source[1])
                if not 0 <= peer < count:
                    raise ValidationError("PLUMED 日志引用了不在配置中的 walker。")
            read = re.search(r"(\d+) Gaussians read\b", line)
            if read is not None and peer is not None:
                counts[peer] += int(read[1])
                peer = None
    return counts


def run_walkers(_method, inputs, params, folder, gmx, command):
    if params["steps"] < 3 * max(params["pace"], params["walker_read_stride"]) or max(
        params["stride"], params["colvar_stride"]
    ) > params["steps"]:
        raise ValidationError("运行步数须覆盖至少三次沉积、三次同步及可用轨迹输出。")
    probe = command([gmx, "--version"], timeout=30, echo_output=False)
    version = probe.stdout + "\n" + probe.stderr
    environment = _plumed_kernel(inputs, version)
    kernel = (Path(environment["PLUMED_KERNEL"]),) if environment else ()
    tmpi = re.search(r"(?mi)^\s*MPI\s+library:\s*thread_mpi\b", version) is not None
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    _check_thermostat(base, params["temperature_K"])
    groups = read_index_atom_groups(inputs["index"])
    atoms = len(_structure_atoms(inputs["structure"]))
    text, units = build_metadynamics(params["cvs"], groups, atoms, params, well_tempered=True)
    shared = folder / "shared-bias"
    shared.mkdir()
    count = params["walkers"]
    barrier = Barrier(count, timeout=240)
    seeds = Random(params["seed"]).sample(range(1, 2**31), 2 * count)

    def run_one(index):
        prefix = f"walker-{index:03d}"
        directory = folder / prefix
        directory.mkdir()
        deck = directory / "plumed.dat"
        sharing = (f"WALKERS_N={count} WALKERS_ID={index} WALKERS_DIR=../shared-bias "
                   f"WALKERS_RSTRIDE={params['walker_read_stride']}")
        deck.write_text(text.replace("\nPRINT", f" {sharing}\nPRINT", 1), encoding="ascii")
        settings = {**base, "gen-vel": "yes", "gen-temp": params["temperature_K"],
                    "gen-seed": seeds[2*index], "ld-seed": seeds[2*index+1],
                    "continuation": "no", "nsteps": params["steps"], "init-step": 0, "tinit": 0,
                    "nstxout-compressed": params["stride"], "compressed-x-grps": ""}
        hills = shared / f"HILLS.{index}"
        colvar = directory / "COLVAR"
        try:
            files = run_native_stage(
                directory, "walker", gmx, command, params, settings=settings,
                gro=inputs["structure"], top=inputs["topology"], ndx=inputs["index"],
                plumed=deck, extra_files={"colvar": colvar, "hills": hills}, resume=False, tmpi=tmpi,
                plumed_inputs=kernel, engine_env=environment, before_mdrun=barrier.wait,
            )
        except Exception:
            barrier.abort()
            raise
        files["plumed_input"] = deck
        plumed_log = directory / "PLUMED.OUT"
        if plumed_log.is_file():
            files["plumed_log"] = plumed_log
        return prefix, files, _peer_hills(files.get("plumed_log", files["log"]), count), _plumed_table(hills)[1]

    outputs, reads, deposited, roles = {}, [], [], []
    with ThreadPoolExecutor(max_workers=count) as pool:
        for prefix, files, read_counts, hills_count in pool.map(run_one, range(count)):
            outputs.update({f"{prefix}/{role}": file for role, file in files.items()})
            reads.append(read_counts)
            deposited.append(hills_count)
            roles.append(f"{prefix}/hills")
    for i, row in enumerate(reads):
        if row[i] or any(value <= 0 for j, value in enumerate(row) if i != j):
            raise ValidationError("PLUMED 日志未确认所有 walker 实际读取到彼此的 Gaussian。请增加重叠运行时间。")
    return outputs, {
        "time_step_ps": dt, "temperature_K": params["temperature_K"], "time_semantics": "shared_time_dependent_bias",
        "cv_units": units, "well_tempered": True, "walls_applied": any("wall_kappa" in row for row in params["cvs"]),
        "hills_roles": roles, "deposited_hills_by_walker": deposited, "peer_hills_read": reads,
        "interpretation": "Independent MD walkers exchange bias files, without configuration swaps.",
    }
