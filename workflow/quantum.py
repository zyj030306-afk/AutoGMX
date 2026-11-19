"""Audited isolated-substrate QM single-point calculations with xTB."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping

from .checkpoint import CheckpointStore
from .components import Component
from .errors import DependencyError, ValidationError
from .runner import CommandRunner


ENERGY_PATTERN = re.compile(r"TOTAL ENERGY\s+([-+]?\d+(?:\.\d+)?(?:[Ee][-+]?\d+)?)\s+Eh", re.I)


def run_substrate_qm(target_pdb, component, config, project_root, runner, checkpoints, environment,
                     *, topology=None):
    qm = config.get("qm", {})
    if qm.get("enabled") and qm.get("engine", "xtb") == "gaussian":
        from .gaussian_substrate import run_substrate_optimization
        if component.id != qm.get("target_component") or "heme-center" in component.flags:
            raise ValidationError("Gaussian substrate selection does not match an ordinary QM target")
        return run_substrate_optimization(target_pdb, component, config, project_root,
                                          runner, checkpoints, environment, topology=topology)
    return run_qm_single_point(target_pdb, component, config, project_root, runner, checkpoints, environment)


def run_qm_single_point(
    target_pdb: Path,
    component: Component,
    config: Mapping[str, Any],
    project_root: Path,
    runner: CommandRunner,
    checkpoints: CheckpointStore,
    environment: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Run one GFN-xTB single point on the selected initial substrate geometry."""
    qm = config.get("qm", {})
    if not qm.get("enabled", False):
        return None
    if str(qm.get("target_component")) != component.id:
        raise ValidationError("QM component mapping does not match the selected target")

    qm_dir = project_root / "analysis" / "qm" / "initial_substrate"
    xyz = qm_dir / "qm_target.xyz"
    output = qm_dir / "xtb.out"
    summary_path = qm_dir / "qm_summary.json"
    if checkpoints.is_complete(
        "qm_initial_substrate", [xyz, output, summary_path], inputs=[target_pdb],
    ):
        return json.loads(summary_path.read_text(encoding="utf-8"))
    existing = [path for path in (xyz, output, summary_path) if path.exists()]
    if existing:
        raise ValidationError(
            "Untracked QM output exists; move it aside before rerunning: "
            + ", ".join(str(path) for path in existing)
        )

    tools = environment.get("optional_tools", {})
    xtb = tools.get("xtb") if isinstance(tools, Mapping) else None
    obabel = tools.get("obabel") if isinstance(tools, Mapping) else None
    if not xtb or not obabel:
        raise DependencyError("Selected QM calculation requires both xtb and obabel")
    qm_dir.mkdir(parents=True, exist_ok=True)
    ph = float(config.get("environment", {}).get("ph", 7.4))
    runner.run(
        [str(obabel), str(target_pdb), "-O", str(xyz), "-p", f"{ph:g}"],
        cwd=qm_dir, required_inputs=[target_pdb], expected_outputs=[xyz],
    )
    method = str(qm.get("method", "gfn2")).lower()
    gfn = "1" if method == "gfn1" else "2"
    charge = int(qm.get("charge", 0))
    unpaired = int(qm.get("unpaired_electrons", 0))
    command = [
        str(xtb), str(xyz), "--scc", "--gfn", gfn,
        "--chrg", str(charge), "--uhf", str(unpaired),
    ]
    solvent = str(qm.get("solvent", "water")).strip().lower()
    if solvent and solvent != "none":
        command.extend(["--alpb", solvent])
    threads = max(1, int(config.get("hardware", {}).get("openmp_threads", 1)))
    result = runner.run(
        command, cwd=qm_dir, required_inputs=[xyz],
        env={"OMP_NUM_THREADS": str(threads), "MKL_NUM_THREADS": str(threads)},
    )
    combined = result.stdout + "\n" + result.stderr
    output.write_text(combined, encoding="utf-8")
    match = ENERGY_PATTERN.search(combined)
    if not match:
        raise ValidationError("xTB finished but TOTAL ENERGY could not be parsed from its output")
    energy_hartree = float(match.group(1))
    summary = {
        "status": "completed",
        "scope": "isolated selected substrate at the initial MD geometry; not coupled QM/MM MD",
        "component_id": component.id,
        "component_label": component.label,
        "engine": "xtb",
        "method": method,
        "task": "single-point",
        "charge": charge,
        "unpaired_electrons": unpaired,
        "solvent": solvent,
        "energy_hartree": energy_hartree,
        "energy_kj_mol": energy_hartree * 2625.4996394799,
        "input_pdb": str(target_pdb),
        "input_xyz": str(xyz),
        "output": str(output),
        "threads": threads,
    }
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    checkpoints.complete(
        "qm_initial_substrate", [xyz, output, summary_path], summary, inputs=[target_pdb],
    )
    return summary
