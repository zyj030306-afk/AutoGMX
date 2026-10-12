"""Qt-free artifact inventory and revision-addressed, atomic commit records.

Consumers start at manifest/artifact_manifest.json and verify its referenced
immutable snapshots, never the non-authoritative run_manifest.json mirror.
Callers must keep the analysis tree stable during registration/publication.
"""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import json
import time

from analysis.provenance import (
    RunProvenance, canonical_json, digest_json, hash_file_sha256, iter_canonical_json,
    normalize_relative_path,
)
from analysis.result_model import AnalysisResult, AnalysisStatus, freeze_json, thaw_json


PUBLICATION_STATES = {'analysis_complete', 'reports_complete', 'invalid'}
PUBLICATION_CONTROL_PATHS = {
    'summary:analysis_summary.json': 'analysis_summary.json',
    **{f'report:{name}': f'report/{name}' for name in (
        'MD_analysis_report.md', 'MD_analysis_report.html', 'MD_analysis_report.pdf',
        'MD_analysis_report_trace.json', 'report_manifest.json',
    )},
}
FINAL_REPORT_CONTROL_PATHS = {
    **{f'final_report:{name}': f'report/{name}' for name in (
        'final_report.md', 'final_report.html', 'final_report_trace.json',
    )},
    'final_report:consistency': 'evidence/report_consistency.json',
}


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{name} must be a nonblank string')


def _digest(value, name):
    if not isinstance(value, str) or re.fullmatch(r'[0-9a-f]{64}', value) is None:
        raise ValueError(f'{name} must be a lowercase SHA-256 digest')


def _relative(value):
    _text(value, 'relative_path')
    parts = value.split('/')
    if (PurePosixPath(value).is_absolute() or '\\' in value or ':' in value
            or any(part in ('', '.', '..') for part in parts)):
        raise ValueError(f'Unsafe relative path: {value}')
    return value


def _execution_id(value):
    _relative(value)
    if ('/' in value or value.endswith(('.', ' '))
            or re.search(r'[<>"|?*\x00-\x1f]', value)
            or re.match(r'^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', value, re.I)):
        raise ValueError('execution_id must be one safe path component')


def _no_links(path):
    """Reject symlinks and all Windows reparse points, including junctions."""
    for part in (path, *path.parents):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError(f'Symlink or reparse point is not allowed: {part}')


def _root(root):
    path = Path(root).absolute()
    _no_links(path)
    if not path.is_dir():
        raise ValueError('Analysis root must be an existing directory')
    return path.resolve()


def _safe_path(root, path):
    path = Path(path)
    path = path if path.is_absolute() else root / path
    if '..' in path.parts:
        raise ValueError('Path traversal is not allowed')
    _no_links(path)
    relative = normalize_relative_path(root, path)
    _relative(relative)
    return root / relative


def _file(root, path):
    path = _safe_path(root, path)
    if not path.is_file():
        raise ValueError(f'Artifact must be an existing regular file: {path}')
    size = path.stat().st_size
    if size == 0:
        raise ValueError(f'Empty artifact: {path}')
    return path, size, hash_file_sha256(path)


def _record_id(value):
    return digest_json({key: getattr(value, key) for key in (
        'run_id', 'execution_id', 'analysis_id', 'object_id', 'relative_path', 'sha256')})


@dataclass(frozen=True)
class ArtifactRecord:
    artifact_id: str
    run_id: str
    execution_id: str
    analysis_id: str
    object_id: str
    relative_path: str
    sha256: str
    size: int
    status: AnalysisStatus
    method: str
    method_version: str
    analysis_definition_digest: str
    dependencies: tuple[str, ...]
    source_hashes: Mapping[str, str]
    created_at: str

    def __post_init__(self):
        for name in ('run_id', 'artifact_id', 'sha256', 'analysis_definition_digest'):
            _digest(getattr(self, name), name)
        for name in ('analysis_id', 'object_id', 'method', 'method_version', 'created_at'):
            _text(getattr(self, name), name)
        _execution_id(self.execution_id)
        _relative(self.relative_path)
        if self.relative_path.split('/')[0].lower() == 'manifest':
            raise ValueError('manifest/ is reserved for publication control files')
        if type(self.size) is not int or self.size < 1:
            raise ValueError('Artifact size must be a positive integer')
        object.__setattr__(self, 'status', AnalysisStatus(self.status))
        if self.analysis_id == 'publication_control' and (
                self.status is not AnalysisStatus.NOT_APPLICABLE
                or {**PUBLICATION_CONTROL_PATHS, **FINAL_REPORT_CONTROL_PATHS}.get(self.object_id) != self.relative_path):
            raise ValueError('Invalid publication control status or generated path')
        if not isinstance(self.dependencies, (tuple, list)):
            raise TypeError('dependencies must be a list or tuple')
        for dependency in self.dependencies:
            _text(dependency, 'dependency')
        object.__setattr__(self, 'dependencies', tuple(self.dependencies))
        if not isinstance(self.source_hashes, Mapping):
            raise TypeError('source_hashes must be a mapping')
        for key, value in self.source_hashes.items():
            _text(key, 'source_hashes key')
            _digest(value, 'source hash')
        object.__setattr__(self, 'source_hashes', freeze_json(self.source_hashes))
        if self.artifact_id != _record_id(self):
            raise ValueError('artifact_id does not match its identity')

    def to_dict(self):
        value = {field.name: getattr(self, field.name) for field in fields(self)}
        value['status'] = self.status.value
        return thaw_json(value)

    @classmethod
    def from_dict(cls, value):
        return cls(**value)


@dataclass(frozen=True)
class ArtifactManifest:
    schema_version: int
    run_id: str
    execution_id: str
    revision: int
    previous_manifest_sha256: str | None
    publication_state: str
    run_manifest_relative_path: str
    run_manifest_sha256: str
    results_relative_path: str
    results_sha256: str
    # Digest of the canonical numerical result registry.  Keeping this on the
    # authoritative manifest makes it possible to compare the manifest,
    # immutable results envelope, mirrors and report controls without
    # treating publication-control artifacts as numerical results.
    result_set_digest: str
    artifacts: tuple[ArtifactRecord, ...]
    publication_transaction_id: str | None = None

    def __post_init__(self):
        if type(self.schema_version) is not int or self.schema_version not in (1, 2):
            raise ValueError('Unsupported artifact manifest schema version')
        if self.schema_version == 2:
            _digest(self.publication_transaction_id, 'publication_transaction_id')
        elif self.publication_transaction_id is not None:
            raise ValueError('Schema 1 cannot carry a publication transaction identity')
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError('revision must be a positive integer')
        _execution_id(self.execution_id)
        for name in ('run_id', 'run_manifest_sha256', 'results_sha256', 'result_set_digest'):
            _digest(getattr(self, name), name)
        if self.previous_manifest_sha256 is not None:
            _digest(self.previous_manifest_sha256, 'previous_manifest_sha256')
        if self.revision == 1 and self.previous_manifest_sha256 is not None:
            raise ValueError('First revision cannot have a previous manifest')
        if self.publication_state not in PUBLICATION_STATES:
            raise ValueError('Invalid publication_state')
        for name in ('run_manifest_relative_path', 'results_relative_path'):
            _relative(getattr(self, name))
        if not isinstance(self.artifacts, (tuple, list)) or any(
                not isinstance(item, ArtifactRecord) for item in self.artifacts):
            raise TypeError('artifacts must contain ArtifactRecord values')
        object.__setattr__(self, 'artifacts', tuple(self.artifacts))
        paths = set()
        for record in self.artifacts:
            _lineage(record, self)
            key = os.path.normcase(record.relative_path)
            if key in paths:
                raise ValueError('Duplicate artifact relative path')
            paths.add(key)

    def to_dict(self):
        value = {field.name: getattr(self, field.name) for field in fields(self) if field.name != 'artifacts'}
        value['artifacts'] = [record.to_dict() for record in self.artifacts]
        if self.schema_version == 1:
            value.pop('publication_transaction_id')
        return value

    @classmethod
    def from_dict(cls, value):
        data = dict(value)
        if data.get('schema_version') == 1 and 'publication_transaction_id' in data:
            raise ValueError('Schema 1 forbids publication_transaction_id')
        data['artifacts'] = tuple(ArtifactRecord.from_dict(record) for record in data['artifacts'])
        return cls(**data)


def _lineage(value, provenance):
    if (value.run_id, value.execution_id) != (provenance.run_id, provenance.execution_id):
        raise ValueError('Mismatched run/execution lineage')


def _replace_with_retry(source, target, *, attempts: int = 8):
    """Replace a same-directory file, tolerating short Windows AV/file locks."""
    source = os.fspath(source)
    target = os.fspath(target)
    last_error = None
    for attempt in range(max(1, int(attempts))):
        try:
            os.replace(source, target)
            return
        except PermissionError as exc:
            last_error = exc
            if attempt + 1 >= max(1, int(attempts)):
                raise
            # Windows can briefly retain a just-read report/table handle.  A
            # bounded retry preserves atomicity without masking a persistent
            # permission failure.
            time.sleep(0.025 * (attempt + 1))
    if last_error is not None:  # pragma: no cover - defensive loop guard
        raise last_error


def atomic_write_bytes(path, payload):
    """Atomically replace *path* with bytes, preserving a prior file on error."""
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TypeError('payload must be bytes-like')
    path = Path(path).absolute()
    _no_links(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent,
    )
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(bytes(payload))
            stream.flush()
            os.fsync(stream.fileno())
        _no_links(path)
        _replace_with_retry(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def atomic_write_json(path, value):
    """Flush a same-directory temp file, then atomically replace one JSON file.

    An exception before os.replace leaves the old file untouched. Filesystem
    power-loss durability is platform dependent; this is process atomicity.
    """
    path = Path(path).absolute()
    _no_links(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent,
    )
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            for chunk in iter_canonical_json(value):
                stream.write(chunk.encode('utf-8'))
            stream.flush()
            os.fsync(stream.fileno())
        _no_links(path)
        _replace_with_retry(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _immutable_json(path, value):
    # Exclusive creation never modifies an earlier revision. A failed write may
    # leave an uncommitted file; the next publication reserves a fresh revision.
    with path.open('xb') as stream:
        for chunk in iter_canonical_json(value):
            stream.write(chunk.encode('utf-8'))
        stream.flush()
        os.fsync(stream.fileno())


class ArtifactManifestWriter:
    def __init__(self, root, provenance: RunProvenance):
        self.root = _root(root)
        _execution_id(provenance.execution_id)
        _digest(provenance.run_id, 'run_id')
        self.provenance = provenance
        self._records = {}

    def register_file(self, path, *, analysis_id, object_id, status, method,
                      method_version, analysis_definition_digest, dependencies=(), source_hashes=None):
        path, size, digest = _file(self.root, path)
        relative = normalize_relative_path(self.root, path)
        key = os.path.normcase(relative)
        if key in self._records:
            raise ValueError(f'Duplicate artifact relative path: {relative}')
        identity = dict(run_id=self.provenance.run_id, execution_id=self.provenance.execution_id,
                        analysis_id=analysis_id, object_id=object_id, relative_path=relative, sha256=digest)
        record = ArtifactRecord(
            artifact_id=digest_json(identity), **identity, size=size, status=status,
            method=method, method_version=method_version,
            analysis_definition_digest=analysis_definition_digest, dependencies=dependencies,
            source_hashes={} if source_hashes is None else source_hashes,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        self._records[key] = record
        return record

    def finalize(self, *, results=(), publication_state='analysis_complete', allow_new_execution=False,
                 transaction=None):
        return publish_manifest_revision(self.root, self.provenance, tuple(self._records.values()),
            results=results, publication_state=publication_state,
            allow_new_execution=allow_new_execution, transaction=transaction)


def publish_manifest_revision(root, provenance, artifacts, *, results=(), publication_state='analysis_complete',
                              allow_new_execution=False, transaction=None):
    """Publish a revision; failures keep the prior current commit authoritative.

    results is a sequence of AnalysisResult instances or their to_dict payloads.
    Revisions sharing one root must preserve run/execution lineage. An exclusive
    lock rejects concurrent publishers. After process death its stale lock must
    be removed only after verifying no publisher remains active.
    """
    root = _root(root)
    _execution_id(provenance.execution_id)
    _digest(provenance.run_id, 'run_id')
    if publication_state not in PUBLICATION_STATES:
        raise ValueError('Invalid publication_state')
    artifacts = tuple(artifacts)
    result_payloads = []
    for result in results:
        result = result if isinstance(result, AnalysisResult) else AnalysisResult.from_dict(result)
        _lineage(result, provenance)
        result_payloads.append(result.to_dict())
    for record in artifacts:
        _lineage(record, provenance)
        _, size, digest = _file(root, record.relative_path)
        if size != record.size or digest != record.sha256:
            raise ValueError(f'Artifact changed since registration: {record.relative_path}')
    from .publication_transaction import PublicationTransaction, _assert_active, _diagnostic
    if transaction is None:
        with PublicationTransaction(root, provenance) as owned:
            manifest = publish_manifest_revision(root, provenance, artifacts, results=result_payloads,
                publication_state=publication_state, allow_new_execution=allow_new_execution,
                transaction=owned)
            owned.commit()
            return manifest
    marker = _assert_active(root, transaction)
    if (marker['run_id'], marker['execution_id']) != (provenance.run_id, provenance.execution_id):
        raise ValueError('Publication transaction provenance lineage mismatch')
    directory = _safe_path(root, 'manifest')
    directory.mkdir(exist_ok=True)
    lock = _safe_path(root, 'manifest/.publish.lock')
    descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    cleanup_attempted = False

    def cleanup_lock(primary=None):
        try:
            lock.unlink()
        except BaseException as secondary:
            if primary is None:
                raise
            # Keep the exact publication failure, including interruption
            # types and traceback. Cleanup context is best effort only.
            try:
                _diagnostic(primary, f'Publication lock cleanup failed: {secondary}')
            except BaseException:
                pass

    try:
        os.close(descriptor)
        cleanup_attempted = True
        try:
            result = _publish_locked(root, directory, provenance, artifacts, result_payloads, publication_state,
                                     allow_new_execution=allow_new_execution, transaction=transaction)
        except BaseException as primary:
            cleanup_lock(primary)
            raise
        # A completed publication still has to release its nested lock. Let
        # this cleanup error reach the transaction, which rolls back and
        # leaves the reader fail-closed when this is the first publish.
        cleanup_lock()
        return result
    except BaseException as primary:
        if not cleanup_attempted:
            cleanup_lock(primary)
        raise


def _publish_locked(root, directory, provenance, artifacts, results, state, *, allow_new_execution=False,
                    transaction):
    current = _safe_path(root, 'manifest/artifact_manifest.json')
    previous_digest = None
    revision = 1
    history = _safe_path(root, f'manifest/history/{provenance.execution_id}')
    if current.exists():
        from .result_registry import _unique_object, _reject_constant
        previous = ArtifactManifest.from_dict(json.loads(current.read_text(encoding='utf-8'),
            object_pairs_hook=_unique_object, parse_constant=_reject_constant))
        if not allow_new_execution:
            _lineage(previous, provenance)
        previous_digest = hash_file_sha256(current)
        # Revisions may belong to a fresh execution (and therefore a fresh
        # run_id/execution_id).  Preserve the previous immutable lineage and
        # validate it in its own history directory; only the new revision's
        # records must match the new provenance.
        old_history = _safe_path(
            root,
            f'manifest/history/{previous.execution_id}/revision-{previous.revision:04d}.json',
        )
        if hash_file_sha256(old_history) != previous_digest:
            raise ValueError('Current manifest does not match immutable history hash')
        for relative, expected in (
                (previous.run_manifest_relative_path, previous.run_manifest_sha256),
                (previous.results_relative_path, previous.results_sha256)):
            _, _, digest = _file(root, relative)
            if digest != expected:
                raise ValueError('Previous snapshot hash mismatch')
        revision = previous.revision + 1
    history.mkdir(parents=True, exist_ok=True)
    # Never overwrite abandoned files from an interrupted publication.
    for path in history.iterdir():
        match = re.match(r'revision-(\d+)(?:\.|$)', path.name)
        if match:
            revision = max(revision, int(match.group(1)) + 1)
    prefix = f'manifest/history/{provenance.execution_id}/revision-{revision:04d}'
    run_path = _safe_path(root, prefix + '.run-manifest.json')
    results_path = _safe_path(root, prefix + '.results.json')
    run_payload = provenance.to_dict()
    ordered_results = sorted(
        results,
        key=lambda item: (str(item.get('analysis_id', '')), str(item.get('object_id', ''))),
    )
    numerical_payload = {
        'schema_version': 1, 'run_id': provenance.run_id,
        'execution_id': provenance.execution_id, 'results': ordered_results,
    }
    result_set_digest = digest_json(numerical_payload)
    results_payload = dict(numerical_payload, result_set_digest=result_set_digest)
    # Validate the complete record before writing any immutable snapshots.
    manifest = ArtifactManifest(
        schema_version=2, run_id=provenance.run_id, execution_id=provenance.execution_id,
        revision=revision, previous_manifest_sha256=previous_digest, publication_state=state,
        run_manifest_relative_path=normalize_relative_path(root, run_path),
        run_manifest_sha256=digest_json(run_payload),
        results_relative_path=normalize_relative_path(root, results_path),
        results_sha256=digest_json(results_payload), result_set_digest=result_set_digest,
        artifacts=artifacts, publication_transaction_id=transaction.transaction_id,
    )
    _immutable_json(run_path, run_payload)
    _immutable_json(results_path, results_payload)
    _immutable_json(_safe_path(root, prefix + '.json'), manifest.to_dict())
    atomic_write_json(_safe_path(root, 'manifest/run_manifest.json'), run_payload)
    # The only authoritative commit point; always last.
    atomic_write_json(current, manifest.to_dict())
    from .result_registry import FrozenAnalysisResultRegistry, write_frozen_registry
    copied = tuple(AnalysisResult.from_dict(item) for item in ordered_results)
    snapshot = FrozenAnalysisResultRegistry(1, provenance.run_id, provenance.execution_id,
        result_set_digest, copied)
    write_frozen_registry(_safe_path(root, 'results/analysis_results.json'), snapshot)
    return manifest
