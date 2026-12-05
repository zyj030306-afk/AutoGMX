"""GROMACS stochastic path segments with inherited native phase-space state."""

import csv
import math
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .errors import ValidationError
from .research_conformation import extract_trajectory_gro
from .research_we_sources import matched_source_geometry
from .research_plumed import _check_thermostat, _plumed_kernel, _plumed_table, resolve_atom_selection
from .research_pulling import numeric_xvg, run_native_stage, validate_dynamics_mdp
from .system_builder import read_index_atom_groups


@dataclass(frozen=True)
class Segment:
    id: str
    parent: str | None
    checkpoint: Path
    coordinates: Path
    initial_distance: float
    end_distance: float
    first_hit_step: int | None
    first_hit_distance: float | None
    requested_steps: int
    executed_steps: int


def distance_bounds(values, label):
    if (len(values) != 2 or any(type(value) not in (int, float) or not 0 <= value <= 1e6 for value in values)
            or values[0] >= values[1]):
        raise ValidationError(f"{label}需要有限、严格递增的非负距离区间 [下限, 上限]，单位 nm。")
    return tuple(values)


def inside(value, bounds):
    return bounds[0] <= value <= bounds[1]


def _validate_committor_event(path, hit, dt):
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    marked = "COMMITTED TO BASIN 1" in text
    if marked != (hit[0] is not None):
        raise ValidationError("PLUMED 停机事件与 WE 目标距离记录不一致。")
    if not marked:
        return False
    try:
        row = next(line.split() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#"))
        time, distance, basin = map(float, row)
    except (StopIteration, ValueError) as exc:
        raise ValidationError("PLUMED 停机事件缺少有效的时间、距离和盆地编号。") from exc
    # COMMITTOR prints its time field with six digits after the decimal.
    if (basin != 1 or not math.isclose(time, hit[0] * dt, rel_tol=0, abs_tol=5.1e-7)
            or not math.isclose(distance, hit[1], rel_tol=1e-12, abs_tol=1e-14)):
        raise ValidationError("PLUMED 报告的首个命中与观测网格不一致。")
    return True


class StochasticSegments:
    """Start new trajectories or continue (x, v, box) with a fresh SD random stream."""

    def __init__(self, inputs, params, folder, gmx, command, randomness, *, limit, source_paths=None):
        if not params["ensemble_reviewed"]:
            raise ValidationError("请核对起始构象、全体系原子映射及无额外外力的恒温定容体系。")
        self.base, self.dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
        try:
            external_drive = any(float(value) != 0 for key in ("deform", "cos-acceleration")
                                 for value in self.base.get(key, "").split())
        except ValueError as exc:
            raise ValidationError("MDP 的 deform 或 cos-acceleration 参数无效。") from exc
        if (self.base["integrator"].casefold() != "sd" or self.base.get("pcoupl", "no").casefold() != "no"
                or self.base.get("pbc", "xyz").casefold() != "xyz" or self.base.get("define", "").strip()
                or self.base.get("freezegrps", "").strip() or self.base.get("acc-grps", "").strip() or external_drive
                or any(key.startswith("electric-field-") and value.strip() for key, value in self.base.items())
                or re.search(r"(?mi)^\s*\[\s*\w+_restraints?\s*\]", inputs["topology"].read_text(encoding="utf-8-sig"))):
            raise ValidationError("该路径采样需要无额外势的 sd、NVT 和三维周期边界。")
        _check_thermostat(self.base, params["temperature_K"])
        try:
            damping_times = [float(value) for value in self.base.get("tau-t", "").split()]
        except ValueError as exc:
            raise ValidationError("SD 的 tau-t 必须是有限正数。") from exc
        if (len(damping_times) != len(self.base["ref-t"].split())
                or any(not math.isfinite(value) or value <= 0 for value in damping_times)):
            raise ValidationError("每个 SD 温度组都需要一个有限且为正的 tau-t。")
        self.steps, self.stride = (params[key] for key in ("segment_steps", "observation_stride"))
        if self.steps % self.stride:
            raise ValidationError("分段步数必须是 CV 观测间隔的整数倍。")
        if self.steps // self.stride > 1_000_000:
            raise ValidationError("单段最多输出 100 万个观测间隔。")
        self.source_paths = tuple(source_paths) if source_paths is not None else (inputs["structure"],)
        atom_count, images = matched_source_geometry(self.source_paths)
        pair = resolve_atom_selection(params["distance_atoms"], read_index_atom_groups(inputs["index"]), atom_count)
        if len(pair) != 2:
            raise ValidationError("状态距离需要两个不同的全局原子编号。")
        a, b = pair
        distances = []
        for coordinates, box in images:
            vector = coordinates[a - 1] - coordinates[b - 1]
            periodic = np.asarray(box)
            distances.append(float(np.linalg.norm(vector - np.round(vector / periodic) * periodic)))
        self.source_distances = tuple(distances)
        self.source_distance = distances[0]
        self.plumed = ("UNITS LENGTH=nm ENERGY=kj/mol TIME=ps\n" + f"d: DISTANCE ATOMS={a},{b}\n"
                       + f"PRINT ARG=d STRIDE={self.stride} FILE=COLVAR FMT=%.12g\n")
        result = command([gmx, "--version"], timeout=30, echo_output=False)
        version = result.stdout + "\n" + result.stderr
        self.environment = _plumed_kernel(inputs, version)
        self.kernel = [Path(self.environment["PLUMED_KERNEL"])] if self.environment else []
        self.tmpi = re.search(r"(?mi)^\s*MPI\s+library:\s*thread_mpi\b", version) is not None
        self.inputs, self.params, self.folder, self.gmx, self.command = inputs, params, folder, gmx, command
        self.native_target_stop = params.get("native_target_stop", False)
        self.limit = limit
        self.seeds = iter(randomness.sample(range(1, 2**31), limit * 2))
        self.artifacts = {}
        self.series = []

    def propagate(self, parent=None, *, absorbing=None, source_index=0, steps=None, discard_after_hit=False):
        self.command.runner.raise_if_cancelled()
        if len(self.series) >= self.limit:
            raise ValidationError("WE 原生传播调用数达到上限。请减少轮数或缩短每轮传播长度。")
        steps = self.steps if steps is None else steps
        tag = f"s{len(self.series)+1:05d}"
        directory = self.folder / "segments" / tag
        directory.mkdir(parents=True)
        plumed, colvar = directory / "plumed.dat", directory / "COLVAR"
        native_stop = discard_after_hit and self.native_target_stop
        deck = self.plumed
        events = directory / "TARGET_EVENTS"
        if native_stop:
            low, high = absorbing
            # COMMITTOR uses strict intervals. Adjacent floats preserve the
            # inclusive Python interval for every representable distance.
            lower = math.nextafter(low, -math.inf) if low else -1.0
            upper = math.nextafter(high, math.inf)
            deck = deck.replace("FMT=%.12g", "FMT=%.17g")
            deck += (f"COMMITTOR ARG=d STRIDE={self.stride} BASIN_LL1={lower:.17g} "
                     f"BASIN_UL1={upper:.17g} FILE={events.name} FMT=%.17g\n")
        plumed.write_text(deck, encoding="ascii")
        ld_seed, gen_seed = next(self.seeds), next(self.seeds)
        settings = {**self.base, "nsteps": steps, "init-step": 0, "tinit": 0, "comm-mode": "none",
                    "gen-vel": "no" if parent else "yes", "continuation": "yes" if parent else "no",
                    "gen-temp": self.params["temperature_K"], "gen-seed": gen_seed, "ld-seed": ld_seed,
                    "nstxout-compressed": self.stride, "compressed-x-grps": "", "nstxout": 0, "nstvout": 0,
                    "nstfout": 0}
        files = run_native_stage(directory, "sd", self.gmx, self.command, self.params, settings=settings,
                                 gro=parent.coordinates if parent else self.source_paths[source_index],
                                 top=self.inputs["topology"], ndx=self.inputs["index"],
                                 checkpoint=parent.checkpoint if parent else None, plumed=plumed,
                                 extra_files={"colvar": colvar}, resume=False, tmpi=self.tmpi,
                                 plumed_inputs=self.kernel, engine_env=self.environment,
                                 require_final_structure=not native_stop)
        fields, count = _plumed_table(colvar)
        grid = steps // self.stride + 1
        if fields != ["time", "d"] or count > grid or (not native_stop and count != grid):
            raise ValidationError("原生分段距离记录的列或帧数与计划不符。")
        rows = numeric_xvg(colvar, columns=2)
        if any(not math.isclose(time, i*self.stride*self.dt, rel_tol=1e-9, abs_tol=1e-8) or distance < 0
               for i, (time, distance) in enumerate(rows)):
            raise ValidationError("原生分段距离或时间网格无效。")
        first, last = rows[0][1], rows[-1][1]
        expected = parent.end_distance if parent else self.source_distances[source_index]
        if not math.isclose(first, expected, rel_tol=0, abs_tol=2e-6):
            raise ValidationError("新分段的起始 CV 与源构象或父检查点不相同。")
        hit = (next(((i * self.stride, distance) for i, (_, distance) in enumerate(rows)
                     if inside(distance, absorbing)), (None, None)) if absorbing is not None else (None, None))
        executed = steps
        if native_stop:
            marked = _validate_committor_event(events, hit, self.dt)
            if marked:
                files["target_events"] = events
            if count != grid or not files["structure"].is_file():
                final = files["structure"] if not files["structure"].is_file() else directory / "final-checkpoint.gro"
                time, _ = extract_trajectory_gro(self.gmx, self.command, final, files["tpr"], files["checkpoint"])
                with final.open(encoding="utf-8") as handle:
                    match = re.search(r"\bstep=\s*(\d+)", handle.readline())
                if match is None or not math.isclose(time, int(match[1]) * self.dt, rel_tol=1e-8, abs_tol=1e-5):
                    raise ValidationError("无法核对 WE 原生停机检查点的积分步和时间。")
                executed = int(match[1])
                files["structure"] = final
            if (count != executed // self.stride + 1 or not 0 <= executed <= steps
                    or (marked and executed < hit[0]) or (not marked and executed != steps)):
                raise ValidationError("WE 原生停机的检查点、命中时间和 CV 帧数不一致。")
        item = Segment(tag, parent.id if parent else None, files["checkpoint"], files["structure"],
                       first, last, *hit, steps, executed)
        if discard_after_hit and hit[0] is not None and hit[0] < steps:
            # Expose the speculative tail only as raw trial evidence. A trial
            # checkpoint after the first hit is never passed to a future leg.
            outputs = {f"trial_{role}": path for role, path in files.items()}
            used = directory / "accepted-colvar.xvg"
            with used.open("w", encoding="ascii") as handle:
                handle.writelines(f"{time:.17g} {distance:.17g}\n" for time, distance in rows[:hit[0] // self.stride + 1])
            outputs["colvar"] = used
        else:
            outputs = files
        self.artifacts.update({f"segments/{tag}/{role}": path for role, path in {**outputs, "plumed_input": plumed}.items()})
        self.series.append((item, ld_seed, None if parent else gen_seed))
        return item

    def record(self):
        index = self.folder / "segments.csv"
        with index.open("w", newline="", encoding="ascii") as handle:
            rows = csv.writer(handle)
            rows.writerow(["segment", "parent_segment", "ld_seed", "gen_seed", "initial_distance_nm", "end_distance_nm",
                           "requested_steps", "executed_steps"])
            rows.writerows((item.id, item.parent, sd, velocity, item.initial_distance, item.end_distance,
                            item.requested_steps, item.executed_steps) for item, sd, velocity in self.series)
        return {**self.artifacts, "segments": index}
