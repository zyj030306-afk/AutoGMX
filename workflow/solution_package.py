"""Shared staging and fail-closed publication for solution parameter files."""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path
from collections.abc import Mapping

from .errors import ValidationError
from .state_machine.store import _file_lock
from .transactions import _atomic_json


def solution_component_identity(solution, *, validate_catalog_charge: bool = True):
    """Canonical chemical identity, distinct from the recipe request id."""
    from .solution_catalog import species_record

    component = str(solution.get("component") or "").strip()
    species = str(solution.get("molecular_species") or {
        "NH4Cl": "NH4+", "Tris-HCl": "HTris+",
    }.get(component, component))
    if species.lower() == "methanol":
        species = "methanol"
    record = species_record(species)
    charge = (0 if solution.get("category") == "organic-solvent"
              else int(solution["molecular_ion_charge"]))
    if (validate_catalog_charge and record and record.charge_e is not None
            and record.charge_e != charge):
        raise ValidationError("SOLUTION_PARAMETER_IDENTITY_MISMATCH: catalog formal charge differs")
    return {
        "component_id": (record.component_id if record else species.lower().replace(" ", "_")),
        "molecular_species": record.identifier if record else species,
        "display_name": record.display_name if record else component,
        "formal_charge": charge,
    }


def verify_solution_manifest(path, solution, *, itp, gro, prm=None):
    """Verify declaration and file integrity, not molecular graph identity."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise ValidationError("SOLUTION_STALE_PARAMETER_CACHE: unreadable manifest") from exc
    if not isinstance(payload, Mapping) or payload.get("complete") is not True or payload.get("status") != "COMPLETE":
        raise ValidationError("SOLUTION_STALE_PARAMETER_CACHE: incomplete manifest")
    expected = str(solution.get("component") or "").strip().lower().replace(" ", "_")
    if not expected or payload.get("species_id") != expected:
        raise ValidationError("SOLUTION_PARAMETER_IDENTITY_MISMATCH: declared species differs")
    identity = solution_component_identity(solution)
    if any(payload.get(key) != value for key, value in identity.items()):
        raise ValidationError("SOLUTION_PARAMETER_IDENTITY_MISMATCH: component identity differs")
    hashes = payload.get("files")
    if not isinstance(hashes, Mapping):
        raise ValidationError("SOLUTION_STALE_PARAMETER_CACHE: missing file hashes")
    for kind, value in (("itp", itp), ("gro", gro), ("prm", prm)):
        digest = hashes.get(kind + "_sha256")
        if kind == "prm" and value is None and digest is None:
            continue
        try:
            target = Path(value)
            valid = (isinstance(digest, str) and len(digest) == 64
                     and not target.is_symlink() and target.is_file()
                     and hashlib.sha256(target.read_bytes()).hexdigest() == digest)
        except (OSError, TypeError, ValueError):
            valid = False
        if not valid:
            raise ValidationError(f"SOLUTION_STALE_PARAMETER_CACHE: {kind.upper()} hash mismatch or missing file")
    from .ligand import validate_ligand_files
    files = validate_ligand_files(Path(itp), Path(gro))
    fitted_charge = payload.get("partial_charge_sum")
    if (payload.get("molecule_type_name") != files.molecule_name
            or payload.get("residue_name") != files.residue_name
            or not isinstance(fitted_charge, (int, float))
            or not math.isclose(float(fitted_charge), files.net_charge, abs_tol=1e-8)
            or not math.isclose(float(identity["formal_charge"]), files.net_charge, abs_tol=0.01)):
        raise ValidationError("SOLUTION_PARAMETER_IDENTITY_MISMATCH: molecule/residue/charge differs")
    relocated = payload.get("installed_parameter_include")
    if relocated is not None:
        if not isinstance(relocated, Mapping) or not relocated.get("path"):
            raise ValidationError("SOLUTION_STALE_PARAMETER_CACHE: invalid relocated parameter include")
        shared = Path(path).parent / str(relocated["path"])
        if (not shared.is_file() or shared.is_symlink()
                or hashlib.sha256(shared.read_bytes()).hexdigest() != relocated.get("sha256")):
            raise ValidationError("SOLUTION_STALE_PARAMETER_CACHE: relocated parameter include differs")
    return payload


def prepare_solution_package(
    config, solution, output_dir, runner, *, stem, prepare,
    validate_catalog_charge: bool = True,
):
    """Run a route's existing validator in staging; commit the manifest last.

    This is not graph validation or a content-addressed validated cache.
    Failed and previous files are retained for recovery; no inputs are deleted.
    """
    root = Path(output_dir).resolve()
    if Path(stem).name != stem or stem in {"", ".", ".."}:
        raise ValidationError("Unsafe solution component file stem")
    root.mkdir(parents=True, exist_ok=True)
    # ponytail: serialize publication/preparation per output directory using
    # the existing lock; independent projects retain concurrency.
    with _file_lock(root / ".solution-prepare.lock"):
        staging = Path(tempfile.mkdtemp(prefix=f".{stem}-attempt-", dir=root))
        manifest = root / "parameter_manifest.json"
        identity = solution_component_identity(
            solution, validate_catalog_charge=validate_catalog_charge
        )
        if manifest.is_file():
            try:
                previous = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ValidationError("SOLUTION_COMPONENT_COLLISION: unreadable existing manifest") from exc
            previous_component = previous.get("component") if isinstance(previous, Mapping) else None
            if (str(previous_component or "").lower() != str(solution["component"]).lower()
                    or (previous.get("component_id") and previous["component_id"] != identity["component_id"])):
                raise ValidationError("SOLUTION_COMPONENT_COLLISION: output directory belongs to another component")
            shutil.copy2(manifest, staging / "previous_manifest.json")
        attempt = dict(
            schema_version=3, attempt_id=staging.name, complete=False, status="PREPARING",
            component=solution["component"], input_smiles=solution.get("smiles"),
            category=solution.get("category"),
            **identity, request_id=solution.get("component_id"),
            parameterization=solution.get("parameterization", "import"),
            staging_directory=str(staging))

        def publish_status(payload):
            _atomic_json(manifest, payload)

        publish_status(attempt)
        backups = {}
        changed = []
        try:
            files = prepare(config, staging, runner)
            if files is None:
                raise ValidationError("Active solution preparation returned no parameter files")
            sources = {path.name: path for path in (files.itp, files.gro, files.prm) if path is not None}
            if any(path.resolve().parent != staging for path in sources.values()):
                raise ValidationError("Parameter files must belong to the isolated staging directory")
            targets = [root / f"{stem}.{suffix}" for suffix in ("itp", "gro", "prm")]
            if not set(sources).issubset({p.name for p in targets}):
                raise ValidationError("Unexpected solution parameter filenames")
            hashes = {
                suffix + "_sha256": hashlib.sha256(sources[f"{stem}.{suffix}"].read_bytes()).hexdigest()
                for suffix in ("itp", "gro", "prm") if f"{stem}.{suffix}" in sources}
            # Capture all backups before modifying the first formal output.
            for target in targets:
                if target.is_symlink() or (target.exists() and not target.is_file()):
                    raise ValidationError(f"Unsafe parameter publication target: {target}")
                backup = staging / ("previous-" + target.name)
                if target.is_file():
                    shutil.copy2(target, backup)
                    backups[target] = backup
                else:
                    backups[target] = None
            for target in targets:
                source = sources.get(target.name)
                if source is not None:
                    candidate = staging / ("publish-" + target.name)
                    shutil.copy2(source, candidate)
                    candidate.replace(target)
                    changed.append(target)
                elif target.exists():
                    # Old PRM must not masquerade as part of a new PRM-free package.
                    target.replace(staging / ("retired-" + target.name))
                    changed.append(target)
            for suffix in ("itp", "gro", "prm"):
                key = suffix + "_sha256"
                if key in hashes and hashlib.sha256((root / f"{stem}.{suffix}").read_bytes()).hexdigest() != hashes[key]:
                    raise ValidationError("Published solution parameter hash mismatch")
            payload = {
                **attempt, "complete": True, "status": "COMPLETE",
                "species_id": str(solution["component"]).strip().lower().replace(" ", "_"),
                "parameter_source": "generic_gaff2" if solution.get("parameterization") == "acpype" else "user_reviewed",
                "molecule_type_name": files.molecule_name,
                "residue_name": files.residue_name,
                "partial_charge_sum": files.net_charge,
                "files": hashes,
                "validation_scope": "format_atom_order_residue_count_net_charge",
                "chemical_identity_status": "NOT_VERIFIED",
            }
            publish_status(payload)
            return replace(files, itp=root / files.itp.name, gro=root / files.gro.name,
                           prm=root / files.prm.name if files.prm else None)
        except BaseException as exc:
            rollback_errors = []
            for target in reversed(changed):
                try:
                    backup = backups[target]
                    if backup is not None:
                        restore = staging / ("restore-" + target.name)
                        shutil.copy2(backup, restore)
                        restore.replace(target)
                    elif target.exists():
                        target.replace(staging / ("uncommitted-" + target.name))
                except OSError as rollback_error:
                    rollback_errors.append(f"{target.name}: {rollback_error}")
            failure = {**attempt, "status": "FAILED", "error_type": type(exc).__name__, "error": str(exc),
                       "rollback_status": "FAILED" if rollback_errors else "RESTORED" if changed else "NOT_NEEDED",
                       "rollback_errors": rollback_errors}
            try:
                publish_status(failure)
            except OSError as status_error:
                raise ValidationError(
                    f"Solution publication failed ({exc}); failure manifest could not be written: {status_error}"
                ) from exc
            raise
