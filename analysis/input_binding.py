"""Run-local source freeze and generated lineage, independent of Qt/discovery.

Selected sources may live anywhere. Generated files must be owned by this
publication root and admitted from known parents before numerical consumption.
Preflight does not read source contents; exact identities share the existing
run-local registry at their actual consumers.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path

from .artifact_manifest import _no_links, _root, _safe_path
from workflow.file_identity import _stamp, exact_sha256, exact_analysis_command_scope


class AnalysisInputContractError(RuntimeError):
    """A trust boundary failure, not an optional observable's ValueError."""


class AnalysisExecutionBoundary:
    def __init__(self, root: Path, sources: Mapping[str, Path | None], *,
                 dataset_id: str | None = None, binding_paths: Mapping[str, str] | None = None):
        self.dataset_id = dataset_id
        self.sources: dict[str, Path] = {}
        self._selected: dict[str, Path] = {}
        self._stamps: dict[str, tuple] = {}
        self._source_identity: dict[str, dict[str, object]] | None = None
        self._generated: dict[Path, dict] = {}
        try:
            _no_links(Path(root).absolute())
            Path(root).mkdir(parents=True, exist_ok=True)
            self.root = _root(root)
        except (OSError, ValueError) as exc:
            raise AnalysisInputContractError(f"ARTIFACT_OUTSIDE_PUBLICATION_ROOT: {root}: {exc}") from exc
        for role, raw in sources.items():
            if raw is None and role in (binding_paths or {}):
                raise AnalysisInputContractError(f"DATASET_BINDING_MISMATCH: selected {role} was removed")
            if raw is None:
                continue
            path = Path(raw).expanduser().absolute()
            expected = (binding_paths or {}).get(role)
            if expected is not None and Path(expected).expanduser().resolve() != path.resolve():
                raise AnalysisInputContractError(f"DATASET_BINDING_MISMATCH: {role}: expected {expected}, actual {path}")
            if not path.is_file():
                raise AnalysisInputContractError(f"SELECTED_SOURCE_INPUT_MISSING: {role}: {path}")
            try:
                before = _stamp(path)
                with path.open("rb"):
                    pass  # Readability, not an extra full SHA pass.
                if _stamp(path) != before:
                    raise AnalysisInputContractError(f"INPUT_CHANGED_DURING_RUN: {role}: {path}")
            except OSError as exc:
                raise AnalysisInputContractError(f"EXTERNAL_INPUT_UNREADABLE: {role}: {path}") from exc
            self._selected[role] = path  # Also observe explicit alias retargeting.
            self.sources[role] = path.resolve()
            self._stamps[role] = before

    def verify_sources(self) -> None:
        for role, path in self._selected.items():
            try:
                current = _stamp(path)
            except OSError as exc:
                raise AnalysisInputContractError(f"INPUT_CHANGED_DURING_RUN: {role}: {path}") from exc
            if current != self._stamps[role]:
                raise AnalysisInputContractError(f"INPUT_CHANGED_DURING_RUN: {role}: {path}")

    def source_identity(self) -> dict[str, dict[str, object]]:
        self.verify_sources()
        records = {role: {"sha256": exact_sha256(path), "size": self._stamps[role][3]}
                   for role, path in self.sources.items()}
        self.verify_sources()
        if self._source_identity is None:
            self._source_identity = {role: dict(record) for role, record in records.items()}
        elif records != self._source_identity:
            # Reliable unchanged stamps hit the shared registry. On a filesystem
            # without change-time evidence it deliberately re-reads, never
            # publishes a different content snapshot under the original run.
            raise AnalysisInputContractError("INPUT_CHANGED_DURING_RUN: source content identity")
        return records

    def generated_path(self, path: Path) -> Path:
        try:
            return _safe_path(self.root, path)
        except (OSError, ValueError) as exc:
            raise AnalysisInputContractError(f"ARTIFACT_OUTSIDE_PUBLICATION_ROOT: {path}: {exc}") from exc

    def verify_generated(self, path: Path) -> None:
        resolved = self.generated_path(path)
        record = self._generated.get(resolved)
        if record is None or not resolved.is_file() or exact_sha256(resolved) != record["sha256"]:
            raise AnalysisInputContractError(f"TRAJECTORY_LINEAGE_MISMATCH: unadmitted/changed generated file: {path}")

    def verify_input(self, path: Path) -> None:
        if Path(path).resolve() not in self.sources.values():
            try:
                self.verify_generated(path)
            except AnalysisInputContractError as exc:
                if Path(path).suffix.lower() in {".xtc", ".trr", ".tng"}:
                    raise AnalysisInputContractError(f"TRAJECTORY_LINEAGE_MISMATCH: {path}") from exc
                if Path(path).suffix.lower() == ".tpr":
                    raise AnalysisInputContractError(f"DATASET_BINDING_MISMATCH: topology: {path}") from exc
                raise

    def register_generated(self, path: Path, *, parents: Sequence[Path], role: str) -> None:
        resolved = self.generated_path(path)
        self.verify_sources()
        for parent in parents:
            self.verify_input(parent)
        if not parents or not resolved.is_file():
            raise AnalysisInputContractError(f"TRAJECTORY_LINEAGE_MISMATCH: missing generated file/parents: {path}")
        self._generated[resolved] = {
            "path": resolved.relative_to(self.root).as_posix(), "role": role,
            "sha256": exact_sha256(resolved),
            "parents": [{"sha256": exact_sha256(Path(parent)),
                         "role": next((name for name, source in self.sources.items()
                                       if source == Path(parent).resolve()),
                                      self._generated.get(Path(parent).resolve(), {}).get("role"))}
                        for parent in parents],
        }
        self.verify_sources()

    def admit_native(self, path: Path, *, parent: Path, evidence: Mapping, role: str) -> None:
        self.generated_path(path)
        self.verify_input(parent)
        if (Path(str(evidence.get("path") or "")).resolve() != Path(path).resolve()
                or evidence.get("sha256") != exact_sha256(Path(path))
                or evidence.get("parent_sha256") != exact_sha256(Path(parent))):
            raise AnalysisInputContractError(f"TRAJECTORY_LINEAGE_MISMATCH: native {role}: {path}")
        self.register_generated(path, parents=[parent], role=role)

    def as_dict(self) -> dict[str, object]:
        return {"dataset_id": self.dataset_id, "source_paths": {
                    role: str(path) for role, path in self.sources.items()},
                "generated_lineage": list(self._generated.values())}


class BoundAnalysisRunner:
    """Guard the existing runner, preserving cancellation, counters and reuse."""
    def __init__(self, runner, boundary: AnalysisExecutionBoundary):
        self.runner = runner
        self.boundary = boundary

    def __getattr__(self, name):
        return getattr(self.runner, name)

    def admit_native(self, path, *, parent, evidence, role):
        self.boundary.admit_native(path, parent=parent, evidence=evidence, role=role)

    def validate_native_output(self, path):
        """Check helper-owned targets before any read, write or replacement."""
        self.boundary.verify_sources()
        return self.boundary.generated_path(Path(path))

    def register_native_input(self, path, *, parents=None, role, expected_sha256):
        """Called only by the trusted writer or validated cache reader.

        Probe records describe the backend for this frozen source context;
        selection writers supply their actual topology/index parents instead.
        Required-input verification never calls this method on arbitrary files.
        """
        path = self.validate_native_output(path)
        if exact_sha256(path) != expected_sha256:
            raise AnalysisInputContractError(f"TRAJECTORY_LINEAGE_MISMATCH: native {role}: {path}")
        self.boundary.register_generated(
            path, parents=list(self.boundary.sources.values()) if parents is None else parents,
            role=role,
        )
        if self.boundary._generated[path.resolve()]["sha256"] != expected_sha256:
            raise AnalysisInputContractError(f"TRAJECTORY_LINEAGE_MISMATCH: native {role}: {path}")
        self.boundary.verify_generated(path)

    def _prepare(self, required_inputs, expected_outputs):
        self.boundary.verify_sources()
        required = [Path(item) for item in required_inputs]
        expected = [Path(item) for item in expected_outputs]
        for path in required:
            self.boundary.verify_input(path)
        for path in expected:
            self.boundary.generated_path(path)
        return required, expected

    def _verify_command_inputs(self, command):
        for position, flag in enumerate(command[:-1]):
            if str(flag) in {"-s", "-f", "-n", "-sf"}:
                path = Path(command[position + 1])
                if path.is_file():
                    self.boundary.verify_input(path)

    def run(self, command, *, required_inputs=(), expected_outputs=(), **kwargs):
        required, expected = self._prepare(required_inputs, expected_outputs)
        self._verify_command_inputs(command)
        with exact_analysis_command_scope(self.boundary.root, {}, self.boundary.sources):
            result = self.runner.run(command, required_inputs=required, expected_outputs=expected, **kwargs)
        self.boundary.verify_sources()
        if result.returncode == 0:
            for path in expected:
                if kwargs.get("allow_failure") and (not path.is_file() or path.stat().st_size == 0):
                    continue  # The existing optional outcome handles absence.
                self.boundary.register_generated(path, parents=required, role="command_output")
        return result

    def can_resume(self, command, *, required_inputs=(), expected_outputs=(), **kwargs):
        can_resume = getattr(self.runner, "can_resume", None)
        if not callable(can_resume):
            return False
        required, expected = self._prepare(required_inputs, expected_outputs)
        self._verify_command_inputs(command)
        with exact_analysis_command_scope(self.boundary.root, {}, self.boundary.sources):
            return can_resume(command, required_inputs=required, expected_outputs=expected, **kwargs)


def admit_preprocessed_trajectories(boundary, processed: Mapping[str, object]) -> None:
    boundary.verify_sources()
    for name in ("whole", "nojump", "clustered", "centered", "geometry", "aligned", "fitted",
                 "reference", "geometry_reference", "pbc_reference", "complex"):
        if processed.get(name):
            boundary.verify_generated(Path(processed[name]))
    source = boundary.sources.get("trajectory", boundary.sources.get("coordinates"))
    for role, record in (processed.get("trajectory_roles") or {}).items():
        path = Path(record["path"])
        boundary.verify_generated(path)
        if record.get("source_sha256") != exact_sha256(source) or record.get("sha256") != exact_sha256(path):
            raise AnalysisInputContractError(f"TRAJECTORY_LINEAGE_MISMATCH: {role}")
    aligned = (processed.get("trajectory_roles") or {}).get("aligned")
    if aligned and aligned.get("parent_sha256") != exact_sha256(Path(processed["geometry"])):
        raise AnalysisInputContractError("TRAJECTORY_LINEAGE_MISMATCH: aligned parent")


def admit_heavy_trajectory(boundary, heavy: Mapping[str, object], aligned: Path) -> None:
    path = Path(heavy["trajectory"])
    try:
        boundary.verify_generated(path)
    except AnalysisInputContractError as exc:
        raise AnalysisInputContractError(f"TRAJECTORY_LINEAGE_MISMATCH: heavy: {path}") from exc
    if path.resolve() != Path(aligned).resolve():
        record = boundary._generated[path.resolve()]
        if not any(parent["sha256"] == exact_sha256(Path(aligned)) for parent in record["parents"]):
            raise AnalysisInputContractError(f"TRAJECTORY_LINEAGE_MISMATCH: heavy parent: {path}")


def admit_spatial_trajectories(boundary, spatial: Mapping[str, object], geometry: Path) -> None:
    for role, record in (spatial.get("trajectory_roles") or {}).items():
        path = Path(record["path"])
        boundary.generated_path(path)
        if path.resolve() not in boundary._generated:
            boundary.admit_native(path, parent=geometry, evidence=record, role=role)
        boundary.verify_generated(path)
    for key in ("sasa_analysis_trajectory", "receptor_relative_ligand_trajectory"):
        if spatial.get(key):
            boundary.verify_generated(Path(spatial[key]))
