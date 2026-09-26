#!/usr/bin/env python3
"""Thin target launcher for the authoritative AutoGMX execution layer.

``check`` is read-only preflight.  ``dry-run`` constructs the same typed
``ExecutionPlan``/``JobSpec`` used by a real run and renders the selected
backend without submitting it.  A production ``run`` submits one AutoGMX
worker; it never prepares a topology or invokes bare GROMACS on the login
node.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import shutil
import sys
import types
import uuid
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from typing import Any, Mapping

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = Path(__file__).resolve().parent
EXPECTED_PROFILE_FILE_SHA256 = "__AUTOGMX_PROFILE_SHA256__"
EXPECTED_BOOTSTRAP_SCRIPT_SHA256 = "__AUTOGMX_BOOTSTRAP_SHA256__"
EXPECTED_BOOTSTRAP_DIGEST = "__AUTOGMX_BOOTSTRAP_DIGEST__"
EXPECTED_MANIFEST_FILE_SHA256 = "__AUTOGMX_MANIFEST_SHA256__"
EXPECTED_VERIFIER_FILE_SHA256 = "__AUTOGMX_VERIFIER_SHA256__"
# Source-tree execution has no export substitution.  This normalized-LF hash
# is the trust anchor for the checked-in sibling verifier; exported runners
# use the exact emitted-file hash above instead.
SOURCE_VERIFIER_FILE_SHA256 = "edb38925262fe66cd27bc59f1cc64e0299749e46bf8c1c48e3df8b4425eea06b"
MAX_VERIFIER_SOURCE_BYTES = 2 * 1024 * 1024


def _trusted_verifier_source() -> tuple[Path, bytes]:
    """Return bounded authenticated source bytes without consulting bytecode."""

    launcher = LAUNCHER.resolve(strict=True)
    candidate = launcher / "bundle_verify.py"
    if candidate.is_symlink():
        raise RuntimeError("symlinked bundle verifier is not allowed")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(launcher)
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as exc:
        raise RuntimeError("bundle verifier is missing or escapes launcher directory") from exc
    if resolved.parent != launcher or not resolved.is_file():
        raise RuntimeError("bundle verifier is not the confined launcher file")
    try:
        if resolved.stat().st_size > MAX_VERIFIER_SOURCE_BYTES:
            raise RuntimeError("bundle verifier exceeds source size limit")
        with resolved.open("rb") as handle:
            payload = handle.read(MAX_VERIFIER_SOURCE_BYTES + 1)
    except OSError as exc:
        raise RuntimeError("bundle verifier source cannot be read") from exc
    if len(payload) > MAX_VERIFIER_SOURCE_BYTES:
        raise RuntimeError("bundle verifier exceeds source size limit")
    source_marker = "__AUTOGMX_" + "VERIFIER_SHA256__"
    if EXPECTED_VERIFIER_FILE_SHA256 == source_marker:
        hash_payload = payload.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        expected = SOURCE_VERIFIER_FILE_SHA256
    else:
        hash_payload = payload
        expected = EXPECTED_VERIFIER_FILE_SHA256
    actual = hashlib.sha256(hash_payload).hexdigest()
    if actual != expected:
        raise RuntimeError("bundle verifier integrity mismatch")
    return resolved, payload


def _load_trusted_verifier():
    path, source = _trusted_verifier_source()
    name = "_autogmx_trusted_bundle_verify"
    module = types.ModuleType(name)
    module.__file__ = str(path)
    module.__cached__ = None
    module.__package__ = ""
    module.__loader__ = None
    module.__spec__ = None
    # Compiling the authenticated buffer directly is deliberate: source-file
    # import loaders may accept a timestamp/size-valid __pycache__ entry.
    code = compile(source, str(path), "exec", dont_inherit=True)
    exec(code, module.__dict__)
    return module


try:
    _bundle_verify = _load_trusted_verifier()
except (ImportError, OSError, RuntimeError, SyntaxError, ValueError) as exc:
    print(f"REQUIRED/FAIL trusted bundle verifier: {exc}", file=sys.stderr)
    raise SystemExit(2) from None

capability_status = _bundle_verify.capability_status
confined_path = _bundle_verify.confined_path
dependency_status = _bundle_verify.dependency_status
detect_gromacs = _bundle_verify.detect_gromacs
detect_python = _bundle_verify.detect_python
detect_scheduler = _bundle_verify.detect_scheduler
load_confined_json = _bundle_verify.load_confined_json
load_confined_yaml = _bundle_verify.load_confined_yaml
query_autogmx_capabilities = _bundle_verify.query_autogmx_capabilities
run_probe = _bundle_verify.run_probe
runtime_provenance = _bundle_verify.runtime_provenance
verify_checksums = _bundle_verify.verify_checksums
write_runtime_provenance = _bundle_verify.write_runtime_provenance

def _autogmx_candidates(profile: Mapping[str, Any], python_executable: str) -> list[list[str]]:
    configured = profile.get("autogmx", {}) if isinstance(profile.get("autogmx"), Mapping) else {}
    roots: list[Path] = []
    requested = str(configured.get("root") or "auto")
    if requested != "auto":
        roots.append(Path(requested).expanduser())
    if os.environ.get("AUTOGMX_ROOT"):
        roots.append(Path(os.environ["AUTOGMX_ROOT"]).expanduser())
    candidates: list[list[str]] = []
    for root in roots:
        candidates.extend([
            [str(root / "bin" / "autogmx-workflow")],
            [str(root / "bin" / "autogmx-server")],
            [str(root / "server" / "autogmx-server")],
            [python_executable, str(root / "md_workflow.py")],
        ])
    for command in ("autogmx-workflow", "autogmx-server"):
        found = shutil.which(command)
        if found:
            candidates.append([found])
    return [item for item in candidates if Path(item[-1]).is_file() or shutil.which(item[0])]


def _autogmx_command(profile: dict[str, Any], python_executable: str) -> list[str]:
    candidates = _autogmx_candidates(profile, python_executable)
    if not candidates:
        raise RuntimeError("AutoGMX installation not found; set server_profile.autogmx.root or AUTOGMX_ROOT")
    return candidates[0]


def _worker_command(profile: Mapping[str, Any], python_executable: str) -> list[str]:
    candidates = _autogmx_candidates(profile, python_executable)
    for command in candidates:
        if Path(command[-1]).name == "autogmx-server" or Path(command[0]).name == "autogmx-server":
            return command
    return candidates[0] if candidates else _autogmx_command(dict(profile), python_executable)


def _target_args(command: list[str], operation: str) -> list[str]:
    return [*command, operation, "--config", str(ROOT / "config" / "project.yaml")]


def _autogmx_version(command: list[str], python_executable: str) -> dict[str, Any]:
    """Capture a bounded version probe without starting a workflow."""

    candidate_roots: list[Path] = []
    for item in command[1:]:
        path = Path(item)
        if path.name == "md_workflow.py":
            candidate_roots.append(path.parent)
    executable_path = Path(command[0])
    if executable_path.is_absolute():
        candidate_roots.extend([executable_path.parent, executable_path.parent.parent, executable_path.parent.parent.parent])
    for root in candidate_roots:
        version_file = root / "version.py"
        if version_file.is_file():
            code = "import sys; sys.path.insert(0, %r); from version import __version__; print(__version__)" % str(root)
            try:
                return_code, output = run_probe([python_executable, "-c", code], cwd=ROOT, timeout=20)
            except OSError:
                continue
            if return_code == 0 and output.strip():
                return {"version": output.strip(), "status": "PASS", "source": str(version_file)}
    return_code, output = run_probe([*command, "--version"], cwd=ROOT, timeout=20)
    if return_code == 0:
        return {"version": output.strip() or "unknown", "status": "PASS"}
    return {"version": None, "status": "NOT_EXPOSED", "probe_output": output.strip()[-500:]}


def _execution_api(context: Mapping[str, Any] | None = None):
    """Load the target authoritative execution module when available."""

    try:
        if context:
            profile = context.get("profile", {})
            configured = profile.get("autogmx", {}) if isinstance(profile, Mapping) and isinstance(profile.get("autogmx"), Mapping) else {}
            roots: list[Path] = []
            configured_root = str(configured.get("root") or "auto")
            if configured_root != "auto":
                roots.append(Path(configured_root).expanduser())
            if os.environ.get("AUTOGMX_ROOT"):
                roots.append(Path(os.environ["AUTOGMX_ROOT"]).expanduser())
            command = context.get("autogmx_command", [])
            if isinstance(command, (list, tuple)) and command:
                command_path = Path(str(command[0])).expanduser()
                if command_path.is_absolute():
                    roots.extend([command_path.parent, command_path.parent.parent])
            for root in roots:
                for candidate in (root, root / "server"):
                    if candidate.is_dir() and str(candidate) not in sys.path:
                        sys.path.insert(0, str(candidate))
        from server.execution import (  # type: ignore
            LocalBackend,
            SlurmBackend,
            backend_for_scheduler,
            execution_submission_lock,
            read_authoritative_execution,
            record_authoritative_execution,
        )
        from server.portable_bundle import (
            build_execution_plan,
            build_job_spec,
            prepare_effective_execution_snapshot,
            prepare_execution_override,
            record_execution_override,
            write_effective_execution_snapshot,
        )
        return {
            "LocalBackend": LocalBackend,
            "SlurmBackend": SlurmBackend,
            "backend_for_scheduler": backend_for_scheduler,
            "execution_submission_lock": execution_submission_lock,
            "read_authoritative_execution": read_authoritative_execution,
            "record_authoritative_execution": record_authoritative_execution,
            "write_effective_execution_snapshot": write_effective_execution_snapshot,
            "record_execution_override": record_execution_override,
            "prepare_effective_execution_snapshot": prepare_effective_execution_snapshot,
            "prepare_execution_override": prepare_execution_override,
            "build_execution_plan": build_execution_plan,
            "build_job_spec": build_job_spec,
        }
    except (ImportError, ModuleNotFoundError):
        return None


def _backend_for_owner(api: Mapping[str, Any], owner: str):
    if owner == "slurm":
        return api["SlurmBackend"]()
    try:
        return api["LocalBackend"](owner_root=ROOT)
    except TypeError:
        # Compatibility for injected fake factories and older target modules.
        return api["LocalBackend"]()


def _required_capability_rows(
    manifest: Mapping[str, Any], command: list[str], python_executable: str,
    *, project_config: Path | None = None,
) -> list[dict[str, str]]:
    required = manifest.get("required_capabilities", [])
    available = query_autogmx_capabilities(
        command, python_executable, project_config=project_config,
    )
    return capability_status(required, available)


def _resolved_profile(context: Mapping[str, Any]) -> dict[str, Any]:
    profile = copy.deepcopy(dict(context["profile"]))
    profile["scheduler"] = str(context["scheduler"])
    return profile


def _digest_text(value: str) -> str:
    return hashlib.sha256(value.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def _profile_digest(profile: Mapping[str, Any]) -> str:
    return _digest_text(
        json.dumps(dict(profile), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )


def _bootstrap_digest(profile: Mapping[str, Any]) -> str:
    bootstrap = profile.get("bootstrap", {}) if isinstance(profile.get("bootstrap"), Mapping) else {}
    return _digest_text(json.dumps(bootstrap, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _profile_changes(
    previous: Any, current: Any, path: tuple[str, ...] = (), *,
    budget: list[int] | None = None,
) -> tuple[list[str], dict[str, Any], dict[str, Any]]:
    """Return bounded leaf-level deployment changes for provenance."""

    if budget is None:
        budget = [512]
    if len(path) > 12 or budget[0] <= 0:
        raise RuntimeError("deployment profile change collection exceeds budget")
    budget[0] -= 1
    changed: list[str] = []
    old_values: dict[str, Any] = {}
    new_values: dict[str, Any] = {}
    if isinstance(previous, Mapping) and isinstance(current, Mapping):
        keys: dict[Any, None] = {}
        for source in (previous, current):
            for key in islice(iter(source.keys()), 257):
                if len(keys) >= 256 and key not in keys:
                    raise RuntimeError("deployment profile mapping exceeds budget")
                keys[key] = None
        for key in sorted(keys, key=str):
            child = (*path, str(key))
            if key not in previous or key not in current:
                label = ".".join(child)
                changed.append(label)
                old_values[label] = previous.get(key)
                new_values[label] = current.get(key)
                continue
            nested, nested_old, nested_new = _profile_changes(previous[key], current[key], child, budget=budget)
            changed.extend(nested)
            old_values.update(nested_old)
            new_values.update(nested_new)
        return changed, old_values, new_values
    if previous != current:
        label = ".".join(path) or "profile"
        changed.append(label)
        old_values[label] = previous
        new_values[label] = current
    return changed, old_values, new_values


def _target_source_root(command: list[str]) -> Path | None:
    """Locate a source-style AutoGMX root for the read-only config probe."""

    for token in command:
        path = Path(str(token)).expanduser()
        if path.name == "md_workflow.py" and path.is_file():
            return path.parent.resolve()
        if path.name == "autogmx-server" and path.is_file():
            # Source layout is ``<root>/server/autogmx-server``; installed
            # scripts may instead live in ``<venv>/bin``.  Only use a root
            # that actually contains the workflow package.
            for candidate in (path.parent, path.parent.parent):
                if (candidate / "workflow" / "config.py").is_file():
                    return candidate.resolve()
    return None


def _scientific_preflight(
    project_path: Path,
    command: list[str],
    python_executable: str,
    project: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate the scientific definition without acquiring a project lock.

    The normal ``md_workflow validate`` command owns locks and may persist
    runtime/checkpoint evidence, so it is deliberately not used by ``check``.
    When a source installation is available, call only ``workflow.config``'s
    in-memory loader in a fresh target interpreter.  A thin bundle may point
    at an installed console entry point instead; in that case perform a
    conservative structural check and report that mode explicitly.
    """

    root = _target_source_root(command)
    if root is not None:
        code = (
            "import json, sys\n"
            "from pathlib import Path\n"
            "from workflow.config import load_config\n"
            "try:\n"
            "    cfg = load_config(Path(sys.argv[1]), validation_scope='full')\n"
            "    print(json.dumps({'status':'PASS','mode':'workflow.config',"
            "'project_name': str((cfg.get('project') or {}).get('name') or '')}))\n"
            "except Exception as exc:\n"
            "    print(json.dumps({'status':'FAIL','mode':'workflow.config',"
            "'error': f'{type(exc).__name__}: {exc}'}))\n"
            "    sys.exit(2)"
        )
        env = dict(os.environ)
        existing_pythonpath = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(root) + (os.pathsep + existing_pythonpath if existing_pythonpath else "")
        try:
            return_code, probe_output = run_probe(
                [python_executable, "-c", code, str(project_path)],
                cwd=str(root), env=env, timeout=30,
            )
        except OSError as exc:
            return {"status": "FAIL", "mode": "workflow.config", "error": str(exc)}
        if return_code != 0:
            return {
                "status": "FAIL", "mode": "workflow.config",
                "error": _bundle_verify.probe_diagnostic(probe_output),
            }
        output = probe_output.strip().splitlines()
        for line in reversed(output):
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                return payload
        return {
            "status": "FAIL", "mode": "workflow.config",
            "error": output[-1][-500:] if output else "target loader returned no diagnostic",
        }

    required = ("project", "components", "forcefield", "simulation")
    missing = [name for name in required if not isinstance(project.get(name), Mapping)]
    if missing:
        return {"status": "FAIL", "mode": "structural", "error": "missing mapping(s): " + ", ".join(missing)}
    return {"status": "PASS", "mode": "structural", "diagnostic": "target source package not discoverable"}


def _bootstrap_steps(profile: Mapping[str, Any]) -> list[Any]:
    bootstrap = profile.get("bootstrap", {})
    if not isinstance(bootstrap, Mapping):
        return []
    steps = bootstrap.get("steps", [])
    return list(steps) if isinstance(steps, list) else []


def _require_bootstrap_handoff(
    operation: str,
    profile: Mapping[str, Any],
    *,
    manifest_file_sha256: str,
    profile_file_sha256: str,
    bootstrap_script_sha256: str,
    bootstrap_digest: str,
) -> None:
    """Require proof that the trusted shell completed configured bootstrap."""

    if operation in {"check", "dry-run"} or not _bootstrap_steps(profile):
        return
    expected = ":".join((
        manifest_file_sha256,
        profile_file_sha256,
        bootstrap_script_sha256,
        bootstrap_digest,
    ))
    if os.environ.get("AUTOGMX_BOOTSTRAP_HANDOFF") != expected:
        raise RuntimeError(
            f"{operation} requires a completed trusted launcher bootstrap handoff"
        )


def _preflight(operation: str = "check") -> tuple[int, dict[str, Any] | None]:
    failures = verify_checksums()
    if failures:
        print("REQUIRED/FAIL immutable bundle integrity: " + "; ".join(failures), file=sys.stderr)
        return 2, None
    try:
        manifest_path = confined_path("manifest.json", root=ROOT)
        actual_manifest_file = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        if actual_manifest_file != EXPECTED_MANIFEST_FILE_SHA256:
            raise RuntimeError("manifest.json digest binding mismatch")
        manifest = load_confined_json("manifest.json", root=ROOT)
        profile_relative = str(manifest.get("server_profile") or "config/server_profile.yaml")
        project_relative = str(manifest.get("project_config") or "config/project.yaml")
        profile_path = confined_path(profile_relative, root=ROOT)
        bootstrap_path = confined_path("server_bootstrap.sh", root=ROOT)
        expected_profile_file = str(manifest.get("deployment_profile_file_sha256") or "")
        expected_bootstrap_script = str(manifest.get("bootstrap_script_sha256") or "")
        if expected_profile_file != EXPECTED_PROFILE_FILE_SHA256:
            raise RuntimeError("manifest/profile binding mismatch")
        if expected_bootstrap_script != EXPECTED_BOOTSTRAP_SCRIPT_SHA256:
            raise RuntimeError("manifest/bootstrap-script binding mismatch")
        actual_profile_file = hashlib.sha256(profile_path.read_bytes()).hexdigest()
        actual_bootstrap_script = hashlib.sha256(bootstrap_path.read_bytes()).hexdigest()
        if not expected_profile_file or actual_profile_file != expected_profile_file:
            raise RuntimeError("server_profile.yaml changed; explicit re-export is required")
        if not expected_bootstrap_script or actual_bootstrap_script != expected_bootstrap_script:
            raise RuntimeError("server_bootstrap.sh digest binding mismatch")
        profile = load_confined_yaml(profile_relative, root=ROOT)
        project = load_confined_yaml(project_relative, root=ROOT)
        expected_bootstrap = str(manifest.get("bootstrap_digest") or "")
        if expected_bootstrap != EXPECTED_BOOTSTRAP_DIGEST:
            raise RuntimeError("manifest/canonical-bootstrap binding mismatch")
        actual_bootstrap = _bootstrap_digest(profile)
        if not expected_bootstrap or actual_bootstrap != expected_bootstrap:
            raise RuntimeError("canonical bootstrap content changed; explicit re-export is required")
        inherited_bootstrap = os.environ.get("AUTOGMX_BOOTSTRAP_DIGEST")
        if inherited_bootstrap and inherited_bootstrap != expected_bootstrap:
            raise RuntimeError("launcher/bootstrap digest binding mismatch")
        _require_bootstrap_handoff(
            operation,
            profile,
            manifest_file_sha256=actual_manifest_file,
            profile_file_sha256=actual_profile_file,
            bootstrap_script_sha256=actual_bootstrap_script,
            bootstrap_digest=actual_bootstrap,
        )
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
        print(f"REQUIRED/FAIL confined bundle resource: {exc}", file=sys.stderr)
        return 2, None
    python_executable, python_info = detect_python(profile)
    if python_executable is None:
        print(f"REQUIRED/MISSING Python {python_info}", file=sys.stderr)
        return 2, None
    gromacs_executable, gromacs_info = detect_gromacs(profile)
    if gromacs_executable is None:
        print(f"REQUIRED/MISSING GROMACS {gromacs_info}", file=sys.stderr)
        return 2, None
    scheduler, scheduler_info = detect_scheduler(profile)
    if scheduler_info.get("status") == "REQUIRED/MISSING":
        print(f"REQUIRED/MISSING scheduler {scheduler_info}", file=sys.stderr)
        return 2, None
    try:
        autogmx_command = _autogmx_command(profile, python_executable)
    except (OSError, RuntimeError) as exc:
        print(f"REQUIRED/MISSING AutoGMX: {exc}", file=sys.stderr)
        return 2, None
    scientific_info = _scientific_preflight(
        confined_path(project_relative, root=ROOT), autogmx_command,
        python_executable, project,
    )
    if scientific_info.get("status") != "PASS":
        print(f"REQUIRED/FAIL ScientificDefinition {scientific_info}", file=sys.stderr)
        return 2, None
    rows = dependency_status(manifest, gromacs_executable=gromacs_executable)
    capability_rows = _required_capability_rows(
        manifest, autogmx_command, python_executable,
        project_config=confined_path(project_relative, root=ROOT),
    )
    missing = [row for row in [*rows, *capability_rows] if row["status"] == "REQUIRED/MISSING"]
    for row in rows:
        print(f"{row['status']} {row['name']}")
    for row in capability_rows:
        print(f"{row['status']} capability:{row['name']}")
    print(f"REQUIRED/PASS Python {python_info.get('version')}")
    print(f"REQUIRED/PASS GROMACS {gromacs_executable}")
    print(f"REQUIRED/PASS scheduler {scheduler}")
    print(f"REQUIRED/PASS ScientificDefinition ({scientific_info.get('mode', 'unknown')})")
    context = {
        "manifest": manifest,
        "profile": profile,
        "project": project,
        "python_executable": python_executable,
        "python_info": python_info,
        "gromacs_executable": gromacs_executable,
        "gromacs_info": gromacs_info,
        "scheduler": scheduler,
        "scheduler_info": scheduler_info,
        "autogmx_command": autogmx_command,
        "dependency_rows": rows,
        "capability_rows": capability_rows,
        "scientific_preflight": scientific_info,
        "bootstrap_digest": expected_bootstrap,
    }
    return (2 if missing else 0), context


def _print_dry_run(context: Mapping[str, Any]) -> int:
    api = _execution_api(context)
    if api is None:
        print("REQUIRED/MISSING target AutoGMX execution backend", file=sys.stderr)
        return 2
    try:
        instance = "dry-run-" + str(context["manifest"].get("bundle_id", "preview"))
        resolved_profile = _resolved_profile(context)
        plan = api["build_execution_plan"](
            context["project"], resolved_profile, execution_instance_id=instance,
        )
        worker = _worker_command(context["profile"], context["python_executable"])
        spec = api["build_job_spec"](
            context["project"], resolved_profile, plan, bundle_root=ROOT,
            stage="worker", worker_command=worker,
        )
        is_slurm = context["scheduler"] == "slurm"
        backend_cls = api["SlurmBackend"] if is_slurm else api["LocalBackend"]
        rendered = backend_cls().render(spec)
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"REQUIRED/FAIL dry-run rendering: {exc}", file=sys.stderr)
        return 2
    print("DRY-RUN: no execution instance, prepare, calculation, scheduler submission, or MD was performed")
    print(json.dumps({
        "schema_version": 1,
        "operation": "dry-run",
        "scheduler": context["scheduler"].upper(),
        "scheduler_selection": {
            "requested": str(context["profile"].get("scheduler") or "auto").lower(),
            "selected": context["scheduler"],
            "backend": backend_cls.name,
        },
        "resolved_resources": spec.resources.to_dict(),
        "working_directory": spec.working_directory,
        "execution_plan_digest": plan.digest,
        "job_spec_digest": spec.digest,
        "execution_plan": plan.to_dict(),
        "job_spec": spec.to_dict(),
        "backend_preview": rendered,
        "autogmx_worker_command": list(spec.command),
        "slurm_preview": {
            "submit_argv": ["sbatch", "--parsable"],
            "script": rendered,
        } if is_slurm else None,
        "local_argv_preview": list(spec.command) if not is_slurm else None,
    }, ensure_ascii=False, indent=2))
    return 0


def check(*, dry_run: bool = False) -> int:
    code, context = _preflight("dry-run" if dry_run else "check")
    if context is None:
        return code
    if code:
        return code
    if dry_run:
        return _print_dry_run(context)
    # Do not call target `validate` here: it opens the project lock and may
    # write validation/runtime/checkpoint state.  Formal validation runs in
    # the compute-node worker after scheduler dispatch.
    print("CHECK: side-effect-free preflight PASS")
    return 0


def _build_run_provenance(context: Mapping[str, Any]) -> dict[str, Any]:
    return runtime_provenance(
        context["python_executable"], context["python_info"],
        context["gromacs_executable"], context["gromacs_info"],
        context["scheduler"], context["scheduler_info"],
        [*context["dependency_rows"], *context["capability_rows"]],
        autogmx=_autogmx_version(context["autogmx_command"], context["python_executable"]),
    )


def _write_run_provenance(
    context: Mapping[str, Any], *, execution_instance_id: str, job_id: str | None,
    snapshot: Mapping[str, Any], prepared: Mapping[str, Any] | None = None,
) -> None:
    payload = dict(prepared or _build_run_provenance(context))
    payload.update({
        "execution_instance_id": execution_instance_id,
        "job_id": job_id,
        "snapshot": {
            "schema_version": snapshot.get("schema_version"),
            "execution_instance_id": snapshot.get("execution_instance_id"),
            "project_id": snapshot.get("project_id"),
            "scheduler": snapshot.get("scheduler"),
            "backend": snapshot.get("backend"),
            "job_id": snapshot.get("job_id"),
            "resolved_resources": snapshot.get("resolved_resources"),
            "execution_plan_digest": snapshot.get("execution_plan_digest"),
            "job_spec_digest": snapshot.get("job_spec_digest"),
            "created_at": snapshot.get("created_at"),
        },
    })
    write_runtime_provenance(payload, lock_held=True)


def _workflow_reconciliation(
    authority: Mapping[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Reconcile scheduler completion with AutoGMX workflow evidence.

    A scheduler's ``COMPLETED`` state means only that the worker process
    exited successfully.  It is not proof that AutoGMX persisted all expected
    stage outputs.  Require a durable workflow/stage state whose every node is
    passed or skipped before exposing ``SUCCEEDED`` to the user.
    """

    candidates = (
        (ROOT / "workflow_state.json", "nodes"),
        (ROOT / "stage_status.json", "stages"),
    )
    for path, collection_key in candidates:
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return "RECONCILIATION_REQUIRED", {"evidence": str(path), "diagnostic": f"malformed: {exc}"}
        collection = payload.get(collection_key) if isinstance(payload, Mapping) else None
        if not isinstance(collection, Mapping) or not collection:
            continue
        rows = [item for item in collection.values() if isinstance(item, Mapping)]
        statuses = [str(item.get("status", "")).lower() for item in rows]
        if not statuses or len(statuses) != len(collection):
            return "RECONCILIATION_REQUIRED", {"evidence": str(path), "diagnostic": "incomplete stage records"}
        if any(status in {"failed", "cancelled", "blocked", "stale", "interrupted"} for status in statuses):
            return "FAILED", {"evidence": str(path), "statuses": statuses}
        completion_rows = [
            item for item in rows
            if not (
                authority is not None
                and str(item.get("kind") or "") == "report"
            )
        ]
        completion_statuses = [str(item.get("status", "")).lower() for item in completion_rows]
        if completion_statuses and all(
            status in {"passed", "skipped", "completed"}
            for status in completion_statuses
        ):
            if authority is None:
                return "RECONCILIATION_REQUIRED", {
                    "evidence": str(path), "statuses": statuses,
                    "diagnostic": "terminal labels lack authoritative execution identity",
                }
            execution = payload.get("execution")
            accepted = authority.get("submission", {}).get("accepted_evidence", {})
            plan = accepted.get("execution_plan") if isinstance(accepted, Mapping) else None
            if not isinstance(execution, Mapping) or not isinstance(plan, Mapping):
                return "RECONCILIATION_REQUIRED", {
                    "evidence": str(path), "diagnostic": "execution completion binding is missing",
                }
            expected = {
                "execution_instance_id": authority.get("execution_instance_id"),
                "scheduler_project_id": authority.get("project_id"),
                "execution_plan_digest": authority.get("execution_plan_digest"),
                "expected_stages": list(plan.get("stages", ())),
            }
            mismatches = [key for key, value in expected.items() if execution.get(key) != value]
            if mismatches or execution.get("state") != "completed":
                return "RECONCILIATION_REQUIRED", {
                    "evidence": str(path),
                    "diagnostic": "workflow completion identity mismatch",
                    "mismatches": mismatches,
                }
            node_digest = hashlib.sha256(
                json.dumps(collection, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
            ).hexdigest()
            if execution.get("state_sha256") != node_digest:
                return "RECONCILIATION_REQUIRED", {
                    "evidence": str(path), "diagnostic": "workflow node evidence changed after completion",
                }
            recorded_outputs = execution.get("output_fingerprints")
            if not isinstance(recorded_outputs, list) or not recorded_outputs:
                return "RECONCILIATION_REQUIRED", {
                    "evidence": str(path), "diagnostic": "completion output evidence is missing",
                }
            try:
                from workflow.checkpoint import output_fingerprints
                current_outputs = output_fingerprints(
                    [Path(str(item.get("path"))) for item in recorded_outputs if isinstance(item, Mapping)]
                )
            except Exception as exc:  # noqa: BLE001 - evidence uncertainty fails closed
                return "RECONCILIATION_REQUIRED", {
                    "evidence": str(path), "diagnostic": f"cannot verify completion outputs: {exc}",
                }
            if current_outputs != recorded_outputs:
                return "RECONCILIATION_REQUIRED", {
                    "evidence": str(path), "diagnostic": "completion outputs are missing or changed",
                }
            handoff = ROOT / ".autogmx-control" / "workers" / (
                hashlib.sha256(str(authority["execution_instance_id"]).encode("utf-8")).hexdigest() + ".json"
            )
            try:
                worker = json.loads(handoff.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                return "RECONCILIATION_REQUIRED", {
                    "evidence": str(path), "diagnostic": "worker handoff evidence is missing or malformed",
                }
            if (
                worker.get("execution_instance_id") != authority.get("execution_instance_id")
                or worker.get("project_id") != authority.get("project_id")
                or worker.get("job_id") != authority.get("job_id")
            ):
                return "RECONCILIATION_REQUIRED", {
                    "evidence": str(path), "diagnostic": "worker handoff identity mismatch",
                }
            return "SUCCEEDED", {
                "evidence": str(path), "statuses": statuses,
                "execution_instance_id": authority.get("execution_instance_id"),
                "verified_outputs": len(recorded_outputs),
            }
        return "RECONCILIATION_REQUIRED", {"evidence": str(path), "statuses": statuses}
    return "RECONCILIATION_REQUIRED", {
        "diagnostic": "scheduler completed but no durable AutoGMX stage evidence was found",
    }


def _resume_checkpoint_reconciliation(context: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
    """Use the workflow's GROMACS validator as the sole CPT resume authority."""

    from workflow.md_resume import CPT_VALID, validate_checkpoint_for_resume

    checkpoints = sorted(path for path in ROOT.rglob("*.cpt") if path.is_file())
    if not checkpoints:
        return True, {"status": "NO_CHECKPOINT", "checkpoints": []}
    rows: list[dict[str, Any]] = []
    for checkpoint in checkpoints:
        result = validate_checkpoint_for_resume(
            checkpoint, gmx_executable=str(context["gromacs_executable"]),
        )
        rows.append({
            "path": str(checkpoint.relative_to(ROOT)),
            "state": result.state,
            "detail": result.detail,
            "returncode": result.returncode,
        })
        if result.state != CPT_VALID:
            return False, {"status": "CHECKPOINT_BLOCKED", "checkpoints": rows}
    return True, {"status": "CHECKPOINT_RESUMABLE", "checkpoints": rows}


def _run_submission(context: Mapping[str, Any], *, resume: bool = False) -> int:
    api = _execution_api(context)
    if api is None:
        print("REQUIRED/MISSING target AutoGMX execution backend", file=sys.stderr)
        return 2
    try:
        existing = api["read_authoritative_execution"](ROOT)
    except Exception as exc:  # noqa: BLE001 - malformed ownership is a hard block
        print(f"BLOCK: authoritative execution metadata is invalid: {exc}", file=sys.stderr)
        return 2
    if existing:
        durable_state, durable_evidence = _workflow_reconciliation(existing)
        if durable_state == "SUCCEEDED":
            print(json.dumps({
                "status": "COMPLETED", "diagnostic": "durable workflow evidence is already complete",
                "reconciliation": durable_evidence,
            }, ensure_ascii=False))
            return 0
        existing_state = str(existing.get("state") or "").upper()
        if existing_state in {"SUBMITTED", "PENDING", "RUNNING"}:
            print(json.dumps({"status": "ACTIVE", "job_id": existing.get("job_id"), "execution_instance_id": existing.get("execution_instance_id")}, ensure_ascii=False))
            return 0
        if existing_state not in {"FAILED", "CANCELLED", "TIMEOUT", "PREEMPTED"}:
            print(f"BLOCK: prior execution state {existing_state} requires reconciliation", file=sys.stderr)
            return 2
    if resume:
        checkpoint_ok, checkpoint_evidence = _resume_checkpoint_reconciliation(context)
        if not checkpoint_ok:
            print(
                "BLOCK: checkpoint resume validation failed: "
                + json.dumps(checkpoint_evidence, ensure_ascii=False),
                file=sys.stderr,
            )
            return 2
    # Scheduler execution identity is an attempt identity, not a checkpoint
    # identity. A resume after any terminal retryable outcome is a new UUID.
    instance = str(uuid.uuid4())
    resolved_profile = _resolved_profile(context)
    current_profile_digest = _profile_digest(resolved_profile)
    plan = api["build_execution_plan"](context["project"], resolved_profile, execution_instance_id=instance)
    worker = _worker_command(context["profile"], context["python_executable"])
    spec = api["build_job_spec"](
        context["project"], resolved_profile, plan, bundle_root=ROOT,
        stage="worker", worker_command=worker, resume=resume,
    )
    backend = _backend_for_owner(api, str(context["scheduler"]))
    try:
        with api["execution_submission_lock"](ROOT):
            # Re-read only after acquiring admission.  The optimistic check
            # above is for a quick user response; this one closes the race
            # between two submitters that arrived together.
            admitted = api["read_authoritative_execution"](ROOT)
            if admitted:
                admitted_state = str(admitted.get("state") or "UNKNOWN").upper()
                if admitted_state in {"PENDING", "RUNNING", "SUBMITTED"}:
                    print(json.dumps({
                        "status": "ACTIVE", "job_id": admitted.get("job_id"),
                        "execution_instance_id": admitted.get("execution_instance_id"),
                    }, ensure_ascii=False))
                    return 0
                if admitted_state not in {"FAILED", "CANCELLED", "TIMEOUT", "PREEMPTED"}:
                    print(f"BLOCK: prior execution state {admitted_state} requires reconciliation", file=sys.stderr)
                    return 2
            submission_started_at = datetime.now(timezone.utc).isoformat()
            resolved_environment = {
                "python": {"executable": context["python_executable"], **context["python_info"]},
                "autogmx": {"command": context["autogmx_command"], **_autogmx_version(context["autogmx_command"], context["python_executable"])},
                "gromacs": {"executable": context["gromacs_executable"], **context["gromacs_info"]},
                "scheduler": context["scheduler_info"],
            }
            bootstrap_digest = str(
                context.get("bootstrap_digest")
                or context.get("manifest", {}).get("bootstrap_digest")
                or _bootstrap_digest(context["profile"])
            )
            prepared_snapshot = api["prepare_effective_execution_snapshot"](
                plan, spec, resolved_environment=resolved_environment,
                profile_digest=current_profile_digest, bootstrap_digest=bootstrap_digest,
            )
            prepared_provenance = _build_run_provenance(context)
            exported_profile_digest = str(context["manifest"].get("deployment_profile_digest") or "")
            override_inputs: dict[str, Any] | None = None
            if exported_profile_digest and current_profile_digest != exported_profile_digest:
                exported_profile = context["manifest"].get("deployment_profile", {})
                changed, previous_values, current_values = _profile_changes(exported_profile, resolved_profile)
                override_inputs = {
                    "execution_instance_id": instance,
                    "previous_profile_digest": exported_profile_digest,
                    "current_profile_digest": current_profile_digest,
                    "changed_fields": changed or ["config/server_profile.yaml"],
                    "previous_values": previous_values,
                    "current_values": current_values,
                    "recorded_at": submission_started_at,
                }
                api["prepare_execution_override"](**override_inputs)
            api["record_authoritative_execution"](
                ROOT, execution_instance_id=instance, project_id=plan.project_id,
                scheduler=context["scheduler"], backend=context["scheduler"],
                job_id=None, state="SUBMITTING", submission={},
                execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
                submission_started_at=submission_started_at,
                lock_held=True,
            )
            # A deployment change must have durable, write-once provenance
            # before an external scheduler can accept the changed execution.
            if override_inputs is not None:
                api["record_execution_override"](ROOT, **override_inputs)
            result = backend.submit(spec)
            if result.ambiguous:
                api["record_authoritative_execution"](
                    ROOT, execution_instance_id=instance, project_id=plan.project_id,
                    scheduler=context["scheduler"], backend=context["scheduler"],
                    job_id=None, state="UNKNOWN_OUTCOME", submission=result.to_dict(),
                    execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
                    lock_held=True,
                )
                print("BLOCK: scheduler accepted an ambiguous submission; automatic retry is disabled", file=sys.stderr)
                return 2
            if not result.success:
                api["record_authoritative_execution"](
                    ROOT, execution_instance_id=instance, project_id=plan.project_id,
                    scheduler=context["scheduler"], backend=context["scheduler"],
                    job_id=None, state="FAILED", submission=result.to_dict(),
                    execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
                    lock_held=True,
                )
                print(f"BLOCK: scheduler submission failed: {result.diagnostic or result.stderr}", file=sys.stderr)
                return 2
            submission = result.to_dict()
            accepted_submission = {**submission, "accepted_evidence": prepared_snapshot}
            api["record_authoritative_execution"](
                ROOT, execution_instance_id=instance, project_id=plan.project_id,
                scheduler=context["scheduler"], backend=context["scheduler"],
                job_id=result.job_id, state="SUBMITTED", submission=accepted_submission,
                execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
                lock_held=True,
            )
            snapshot = api["write_effective_execution_snapshot"](
                ROOT, plan, spec,
                resolved_environment=resolved_environment,
                profile_digest=current_profile_digest,
                bootstrap_digest=bootstrap_digest,
                submission=submission,
            )
            _write_run_provenance(
                context, execution_instance_id=instance, job_id=result.job_id,
                snapshot=snapshot, prepared=prepared_provenance,
            )
    except Exception as exc:  # noqa: BLE001 - fail closed at launcher boundary
        print(f"BLOCK: unable to publish authoritative execution metadata: {exc}", file=sys.stderr)
        return 2
    if context["scheduler"] == "slurm":
        print(f"Submitted AutoGMX job\nJob ID: {result.job_id}")
    else:
        print(f"Started AutoGMX local worker\nJob ID: {result.job_id}")
    return 0


def _status() -> int:
    code, context = _preflight("status")
    if context is None:
        return code
    api = _execution_api(context)
    if api is None:
        return _status_locked(context, api)
    try:
        with api["execution_submission_lock"](ROOT):
            return _status_locked(context, api)
    except Exception as exc:  # noqa: BLE001 - authority ownership fails closed
        print(f"BLOCK: unable to update authoritative execution status: {exc}", file=sys.stderr)
        return 2


def _status_locked(context: Mapping[str, Any], api: Mapping[str, Any] | None) -> int:
    metadata_path = ROOT / ".autogmx-control" / "execution.json"
    if not metadata_path.is_file():
        print(json.dumps({"status": "NO_EXECUTION"}, ensure_ascii=False))
        return 0
    if api is None:
        print("BLOCK: authoritative execution backend is unavailable", file=sys.stderr)
        return 2
    metadata = api["read_authoritative_execution"](ROOT, check_local_liveness=False)
    if metadata is None:
        print(json.dumps({"status": "NO_EXECUTION"}, ensure_ascii=False))
        return 0
    owner = str(metadata.get("backend") or "").lower()
    if owner != str(metadata.get("scheduler") or "").lower():
        print("BLOCK: authoritative scheduler/backend ownership mismatch", file=sys.stderr)
        return 2
    if owner != str(context["scheduler"]).lower():
        print(
            f"BLOCK: current scheduler {context['scheduler']} differs from execution owner {owner}",
            file=sys.stderr,
        )
        return 2
    job_id = metadata.get("job_id")
    scheduler_state = str(metadata.get("state") or "UNKNOWN").upper()
    if owner == "slurm" and job_id:
        status = api["SlurmBackend"]().status(str(job_id))
        if status.state == "UNKNOWN":
            print(
                "BLOCK: scheduler state is unknown; authoritative execution requires reconciliation",
                file=sys.stderr,
            )
            return 2
        scheduler_state = status.state
        metadata["scheduler_status"] = status.to_dict()
        workflow_state = None
        reconciliation = None
        authority_state = str(metadata.get("state") or "UNKNOWN").upper()
        if authority_state in {"FAILED", "CANCELLED", "TIMEOUT", "PREEMPTED"}:
            metadata["state"] = authority_state
        elif status.state == "COMPLETED":
            workflow_state, reconciliation = _workflow_reconciliation(metadata)
            metadata["reconciliation"] = reconciliation
            metadata["state"] = workflow_state
        elif authority_state != "COMPLETED":
            metadata["state"] = status.state
        if str(metadata.get("state") or "").upper() != authority_state:
            api["record_authoritative_execution"](
                ROOT,
                execution_instance_id=str(metadata.get("execution_instance_id") or "unknown"),
                scheduler=owner, backend=owner,
                job_id=str(job_id),
                state=str(metadata.get("state") or status.state),
                workflow_state=workflow_state,
                submission={"scheduler_status": status.to_dict(), "reconciliation": reconciliation},
                execution_plan_digest=metadata.get("execution_plan_digest"),
                lock_held=True,
            )
    elif owner == "local":
        scheduler_state = str(metadata.get("state") or "UNKNOWN").upper()
        # A local worker publishes its own lifecycle.  Absence of terminal
        # workflow evidence while it is active is not a terminal scheduler
        # observation and must not poison later RUNNING/COMPLETED transitions.
        if scheduler_state == "COMPLETED":
            workflow_state, reconciliation = _workflow_reconciliation(metadata)
            metadata["state"] = workflow_state if workflow_state != "RECONCILIATION_REQUIRED" else "RECONCILIATION_REQUIRED"
            metadata["reconciliation"] = reconciliation
            if str(metadata["state"]).upper() != scheduler_state:
                api["record_authoritative_execution"](
                    ROOT,
                    execution_instance_id=str(metadata.get("execution_instance_id") or "unknown"),
                    scheduler=owner, backend=owner, job_id=str(job_id),
                    state=str(metadata["state"]), workflow_state=workflow_state,
                    submission={"reconciliation": reconciliation},
                    execution_plan_digest=metadata.get("execution_plan_digest"),
                    lock_held=True,
                )
    print(json.dumps({"AutoGMX": metadata.get("state"), "Scheduler": owner.upper(), "Job": job_id, "execution_instance_id": metadata.get("execution_instance_id")}, ensure_ascii=False, indent=2))
    return 0


def _cancel() -> int:
    code, context = _preflight("cancel")
    if context is None or code:
        return code
    api = _execution_api(context)
    if api is None:
        return 2
    try:
        with api["execution_submission_lock"](ROOT):
            return _cancel_locked(context, api)
    except Exception as exc:  # noqa: BLE001 - do not cancel without ownership
        print(f"BLOCK: unable to cancel authoritative execution: {exc}", file=sys.stderr)
        return 2


def _cancel_locked(context: Mapping[str, Any], api: Mapping[str, Any]) -> int:
    metadata_path = ROOT / ".autogmx-control" / "execution.json"
    if not metadata_path.is_file():
        print("No authoritative AutoGMX execution to cancel", file=sys.stderr)
        return 2
    metadata = api["read_authoritative_execution"](ROOT, check_local_liveness=False)
    if metadata is None:
        print("No authoritative AutoGMX execution to cancel", file=sys.stderr)
        return 2
    owner = str(metadata.get("backend") or "").lower()
    if owner != str(metadata.get("scheduler") or "").lower():
        print("BLOCK: authoritative scheduler/backend ownership mismatch", file=sys.stderr)
        return 2
    if owner != str(context["scheduler"]).lower():
        print(
            f"BLOCK: current scheduler {context['scheduler']} differs from execution owner {owner}",
            file=sys.stderr,
        )
        return 2
    job_id = str(metadata.get("job_id") or "")
    if not job_id:
        print("No canonical scheduler job ID is recorded", file=sys.stderr)
        return 2
    backend = _backend_for_owner(api, owner)
    result = backend.cancel(job_id)
    if not result.cancelled:
        print(f"BLOCK: cancel failed: {result.diagnostic or result.stderr}", file=sys.stderr)
        return 2
    api["record_authoritative_execution"](
        ROOT,
        execution_instance_id=str(metadata.get("execution_instance_id") or "unknown"),
        scheduler=owner, backend=owner, job_id=job_id, state="CANCELLED",
        submission={"cancel": result.to_dict()},
        execution_plan_digest=metadata.get("execution_plan_digest"),
        lock_held=True,
    )
    print(f"Cancelled AutoGMX job: {job_id}")
    return 0


def _run_submission_after_check(*, resume: bool) -> int:
    code, context = _preflight("resume" if resume else "run")
    if context is None or code:
        return code
    return _run_submission(context, resume=resume)


def run_operation(operation: str) -> int:
    if operation == "check":
        return check(dry_run=False)
    if operation == "dry-run":
        return check(dry_run=True)
    if operation == "status":
        return _status()
    if operation == "cancel":
        return _cancel()
    if operation == "resume":
        return _run_submission_after_check(resume=True)
    if operation == "run":
        return _run_submission_after_check(resume=False)
    print(f"unsupported bundle operation: {operation}", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("check", "dry-run", "run", "status", "cancel", "resume"))
    args = parser.parse_args(argv)
    return run_operation(args.operation)


if __name__ == "__main__":
    raise SystemExit(main())
    load_confined_json,
    load_confined_yaml,
