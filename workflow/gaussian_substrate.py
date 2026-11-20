"""Isolated Gaussian optimizations of an explicitly identified substrate."""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from dataclasses import asdict
from pathlib import Path

from .checkpoint import file_fingerprints, fingerprint
from .components import parse_pdb_atoms
from .errors import ConfigurationError, ValidationError
from .gaussian import (ELEMENTS, GaussianSettings, check_electrons, gaussian_program,
                       integer, optimized_xyz, run_gaussian, validate_gaussian_log)
from .ligand import _sections, validate_ligand_files


def substrate_geometry(pdb, topology=None, *, charge=None):
    """Use explicit PDB element columns or the parameterized ITP's atomic numbers."""
    if pdb.suffix.lower() != ".pdb":
        raise ValidationError("Gaussian substrate geometry requires a prepared PDB")
    atoms = parse_pdb_atoms(pdb)
    named = {}
    coords = []
    for atom in atoms:
        symbol = atom.raw[76:78].strip().capitalize()
        if atom.altloc:
            raise ValidationError("Resolve alternate atom locations before Gaussian optimization")
        coords.append((symbol, atom.x, atom.y, atom.z))
        named.setdefault(atom.name, []).append(symbol)
    if topology:
        itp, gro, atomtypes = topology
        validate_ligand_files(itp, gro, expected_charge=charge)
        atom_rows = _sections(itp)["atoms"]
        gro_rows = gro.read_text(encoding="utf-8").splitlines()[2:2 + len(atom_rows)]
        numbers = {}
        if atomtypes.is_file():
            for row in _sections(atomtypes).get("atomtypes", []):
                fields = row.split()
                if len(fields) >= 7 and re.fullmatch(r"\d+", fields[-6]):
                    number = int(fields[-6])
                    if 1 <= number < len(ELEMENTS):
                        numbers[fields[0]] = ELEMENTS[number]
        coords = []
        for row, position in zip(atom_rows, gro_rows):
            fields = row.split()
            symbol = numbers.get(fields[1])
            names = named.get(fields[4], [])
            if not symbol and len(names) == 1:
                symbol = names[0]
            if not symbol and len(fields) >= 8 and fields[4].upper().startswith("H") and 1.0 <= float(fields[7]) < 1.02:
                symbol = "H"
            coords.append((symbol, *(float(position[i:i+8]) * 10 for i in (20, 28, 36))))
    if not all(symbol in ELEMENTS[1:] and all(math.isfinite(v) for v in (x, y, z))
               for symbol, x, y, z in coords):
        raise ValidationError("Gaussian needs finite coordinates and explicit PDB elements or ITP atomic numbers")
    return coords


def substrate_settings(qm):
    if qm.get("task", "optimize") != "optimize":
        raise ConfigurationError("Gaussian substrate task must be optimize")
    mode = qm.get("mode", "export")
    if mode not in {"export", "run"}:
        raise ConfigurationError("Gaussian mode must be export or run")
    settings = GaussianSettings.from_config(qm.get("gaussian", {}))
    multiplicity = integer(qm.get("multiplicity"), "multiplicity", 1, 99)
    return settings, multiplicity, mode


def run_substrate_optimization(target_pdb, component, config, project_root, runner,
                               checkpoints, environment, *, topology=None):
    qm = config["qm"]
    settings, multiplicity, mode = substrate_settings(qm)
    charge = integer(qm.get("charge"), "topology charge", -999, 999)
    coords = substrate_geometry(target_pdb, topology, charge=charge)
    elements = [row[0] for row in coords]
    check_electrons(elements, charge, multiplicity)
    sources = [target_pdb, *(p for p in (topology or ()) if p.is_file())]
    input_structure = config.get("project", {}).get("input_structure")
    if input_structure:
        sources.append(Path(input_structure))
    executable = gaussian_program(qm.get("executable"), environment) if mode == "run" else None
    if executable is not None:
        sources.append(executable)
    identity = fingerprint({"adapter": 1, "component": component.id, "mode": mode,
                            "executable": str(executable), "conditions": asdict(settings),
                            "charge": charge, "multiplicity": multiplicity,
                            "sources": file_fingerprints(sources)})
    root = project_root / "analysis" / "qm" / "gaussian_optimization" / identity[:20]
    root.mkdir(parents=True, exist_ok=True)
    summary_path = root / "qm_summary.json"
    step = "qm_gaussian_" + identity[:20]
    try:
        prior = json.loads(summary_path.read_text(encoding="utf-8"))
        outputs = [summary_path, *map(Path, prior["artifacts"])]
    except (OSError, KeyError, TypeError, ValueError):
        # A missing or damaged summary cannot vouch for a cached attempt.
        pass
    else:
        if checkpoints.is_complete(step, outputs, inputs=sources, scientific_identity=identity):
            return prior
    attempt = Path(tempfile.mkdtemp(prefix="job_", dir=root))
    deck = attempt / "substrate.gjf"
    title = "AutoGMX " + identity[:24]
    positions = "\n".join(f"{s:2} {x:.8f} {y:.8f} {z:.8f}" for s, x, y, z in coords)
    content = settings.apply(f"%chk=substrate.chk\n# {settings.method}/{settings.basis} Opt\n\n"
                             f"{title}\n\n{charge} {multiplicity}\n{positions}\n\n")
    deck.write_text(content, encoding="ascii")
    summary = {"status": "exported", "engine": "gaussian", "task": "optimize", "mode": mode,
               "scope": "isolated substrate geometry optimization", "component_id": component.id,
               "component_label": component.label, "charge": charge, "multiplicity": multiplicity,
               "conditions": asdict(settings), "sources": file_fingerprints(sources),
               "input": str(deck), "identity": identity, "artifacts": [str(deck)]}
    if mode == "run":
        command = run_gaussian(runner, executable, deck)
        log = deck.with_suffix(".log")
        output = log.read_text(encoding="utf-8", errors="replace")
        validate_gaussian_log(content, output, provenance=title)
        xyz = attempt / "optimized.xyz"
        xyz.write_text(optimized_xyz(output, elements), encoding="ascii")
        summary.update(status="completed", converged=True, command=command, returncode=0,
                       output=str(log), optimized_xyz=str(xyz))
        summary["artifacts"].extend([str(log), str(xyz)])
    staged = attempt / "qm_summary.json"
    staged.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(staged, summary_path)
    outputs = [summary_path, *map(Path, summary["artifacts"])]
    checkpoints.complete(step, outputs, {"artifact_sha256": file_fingerprints(outputs)},
                         inputs=sources, scientific_identity=identity)
    return summary


def read_verified_gaussian_preparation(project_root: Path, config):
    """Read preparation evidence only when its current inputs and outputs match."""
    qm = config.get("qm", {})
    if not qm.get("enabled") or qm.get("engine") != "gaussian":
        return None
    try:
        root = project_root.resolve()
        pointer = json.loads((root / "config" / "project_metadata.json").read_text(encoding="utf-8"))["qm"]
        identity = pointer["identity"]
        if not re.fullmatch(r"[0-9a-f]{64}", identity):
            return None
        status = "exported" if qm.get("mode", "export") == "export" else "completed"
        job_root = root / "analysis" / "qm" / "gaussian_optimization" / identity[:20]
        marker_path = root / ".checkpoints" / f"qm_gaussian_{identity[:20]}.json"
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        if marker["config_hash"] != fingerprint(config) or marker["scientific_identity"] != identity:
            return None
        summary_path = job_root / "qm_summary.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        if (summary != pointer or summary["status"] != status
                or summary["engine"] != "gaussian" or summary["component_id"] != qm["target_component"]):
            return None
        outputs = [summary_path, *map(Path, summary["artifacts"])]
        if any(not output.is_file() or not output.resolve().is_relative_to(job_root) for output in outputs):
            return None
        if file_fingerprints(outputs) != marker["metadata"]["artifact_sha256"]:
            return None
        sources = summary["sources"]
        if sources != marker["inputs"] or file_fingerprints(Path(item["path"]) for item in sources) != sources:
            return None
        return summary
    except (OSError, KeyError, TypeError, ValueError):
        return None
