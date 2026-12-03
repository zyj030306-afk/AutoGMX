"""Independent seed generation, native staging and PLUMED table reading."""

import math
import re
from pathlib import Path
from random import Random

from .errors import ValidationError
from .research_plumed import _check_thermostat, _plumed_kernel
from .research_pulling import run_native_stage, validate_dynamics_mdp


def run_plumed_repeats(inputs, params, folder, gmx, command, deck_text, *, references=()):
    if params["stride"] > params["steps"]:
        raise ValidationError("轨迹输出间隔不能超过采样步数。")
    probe = command([gmx, "--version"], timeout=30, echo_output=False)
    version = probe.stdout + "\n" + probe.stderr
    env = _plumed_kernel(inputs, version)
    kernel = (Path(env["PLUMED_KERNEL"]),) if env else ()
    tmpi = re.search(r"(?mi)^\s*MPI\s+library:\s*thread_mpi\b", version) is not None
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    _check_thermostat(base, params["temperature_K"])
    seeds = Random(params["seed"]).sample(range(1, 2**31), 2 * params["replicates"])
    for i in range(params["replicates"]):
        command.runner.raise_if_cancelled()
        prefix = f"replicate-{i:03d}"
        command.emit(f"运行独立重复 {i + 1}/{params['replicates']}")
        directory = folder / prefix
        directory.mkdir()
        deck = directory / "plumed.dat"
        deck.write_text(deck_text, encoding="ascii")
        settings = {**base, "gen-vel": "yes", "gen-temp": params["temperature_K"],
                    "gen-seed": seeds[2 * i], "ld-seed": seeds[2 * i + 1],
                    "continuation": "no", "nsteps": params["steps"], "init-step": 0, "tinit": 0,
                    "nstxout-compressed": params["stride"], "compressed-x-grps": ""}
        native = {"colvar": directory / "COLVAR", "hills": directory / "HILLS"}
        files = run_native_stage(directory, "biased", gmx, command, params, settings=settings,
                                 gro=inputs["structure"], top=inputs["topology"], ndx=inputs["index"],
                                 plumed=deck, extra_files=native, resume=False, tmpi=tmpi,
                                 plumed_inputs=(*kernel, *references), engine_env=env)
        files["plumed_input"] = deck
        log = directory / "PLUMED.OUT"
        if log.is_file():
            files["plumed_log"] = log
        yield prefix, files, dt, seeds[2 * i], seeds[2 * i + 1]


def native_columns(path, columns):
    """Iterate finite named columns in the order requested."""
    fields = None
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("#! FIELDS "):
                header = line.split()[2:]
                if (fields is not None and fields != header or len(header) != len(set(header))
                        or not set(columns).issubset(header)):
                    raise ValidationError(f"{path.name} 的 PLUMED 列定义不完整或不一致。")
                fields = header
                indices = [fields.index(name) for name in columns]
            elif line.strip() and not line.lstrip().startswith("#"):
                values = line.split()
                if fields is None or len(values) != len(fields):
                    raise ValidationError(f"{path.name} 的数据行与列定义不一致。")
                try:
                    selected = tuple(float(values[i]) for i in indices)
                except ValueError as exc:
                    raise ValidationError(f"{path.name} 包含无效数值。") from exc
                if not all(map(math.isfinite, selected)):
                    raise ValidationError(f"{path.name} 包含非有限数值。")
                yield selected
