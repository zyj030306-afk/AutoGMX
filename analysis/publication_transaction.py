"""Analysis publication trust gate and owned, commit-last transaction.

The persistent marker decides reader trust. The independent exclusive owner
prevents writers from sharing a transaction; neither leftover is stolen after
a crash. Numerical outputs, checkpoints and immutable history are evidence.
"""

from collections.abc import Mapping
import json
import os
from pathlib import Path
import secrets
import stat

from .artifact_manifest import (
    ArtifactManifest, PUBLICATION_CONTROL_PATHS, FINAL_REPORT_CONTROL_PATHS,
    _digest, _execution_id, _root, _safe_path, atomic_write_bytes, atomic_write_json,
)
from .provenance import canonical_json, digest_json, hash_file_sha256
from .result_registry import _unique_object, _reject_constant


MARKER_PATH = 'manifest/publication_transaction.json'
OWNER_PATH = 'manifest/.publication.owner'
_ACTIVE = {}
_ENTRY = {}
_ENTERING = {}
_RENDERED_STANDALONE_PATHS = frozenset(
    f'report/MD_analysis_report.{extension}' for extension in ('md', 'html', 'pdf'))
_MARKER_FIELDS = {'schema_version', 'transaction_id', 'generation', 'root', 'run_id',
                  'execution_id', 'phase', 'original', 'candidate'}
_IDENTITY_FIELDS = {'schema_version', 'run_id', 'execution_id', 'revision',
                    'manifest_sha256', 'publication_transaction_id'}
DEFAULT_CONTROL_PATHS = (
    'manifest/run_manifest.json', 'manifest/artifact_manifest.json',
    'results/analysis_results.json', 'analysis_results.json', 'analysis_summary.json',
    'analysis_plan.json', '.analysis_cache/analysis_manifest.json',
    *PUBLICATION_CONTROL_PATHS.values(), *FINAL_REPORT_CONTROL_PATHS.values(),
)
DEFAULT_CONTROL_FOLDERS = ('report', 'tables')


def _diagnostic(exc, message, *, secondary=None):
    """Attach rollback context without requiring Python 3.11 Exception notes."""
    if secondary is not None:
        try:
            message = f'{message}: {secondary}'
        except BaseException:
            message = f'{message}: {type(secondary).__name__} (detail unavailable)'
    try:
        note = getattr(exc, 'add_note', None)
        if note is not None:
            note(message)
            return
    except BaseException:
        pass
    try:
        diagnostics = list(getattr(exc, '_publication_diagnostics', ()))
        diagnostics.append(message)
        setattr(exc, '_publication_diagnostics', diagnostics)
    except BaseException:
        # Never replace or wrap the primary exception merely to report a
        # secondary cleanup failure.
        pass


def _identity(manifest, root):
    return dict(schema_version=manifest.schema_version, run_id=manifest.run_id,
        execution_id=manifest.execution_id, revision=manifest.revision,
        manifest_sha256=hash_file_sha256(_safe_path(root, 'manifest/artifact_manifest.json')),
        publication_transaction_id=manifest.publication_transaction_id)


def _validate_identity(value):
    if not isinstance(value, Mapping) or set(value) != _IDENTITY_FIELDS:
        raise ValueError('Invalid publication identity fields')
    if type(value['schema_version']) is not int or value['schema_version'] not in (1, 2):
        raise ValueError('Invalid publication identity schema')
    if type(value['revision']) is not int or value['revision'] < 1:
        raise ValueError('Invalid publication identity revision')
    _digest(value['run_id'], 'run_id')
    _digest(value['manifest_sha256'], 'manifest_sha256')
    _execution_id(value['execution_id'])
    if value['schema_version'] == 2:
        _digest(value['publication_transaction_id'], 'publication_transaction_id')
    elif value['publication_transaction_id'] is not None:
        raise ValueError('Historical publication cannot carry a transaction identity')


def read_publication_marker(root):
    """Return strict marker data, or None for a genuinely absent marker."""
    root = _root(root)
    path = _safe_path(root, MARKER_PATH)
    try:
        payload = path.read_bytes()
    except FileNotFoundError:
        return None
    value = json.loads(payload.decode('utf-8'), object_pairs_hook=_unique_object,
                       parse_constant=_reject_constant)
    if not isinstance(value, Mapping) or set(value) != _MARKER_FIELDS:
        raise ValueError('Invalid publication marker fields')
    if type(value['schema_version']) is not int or value['schema_version'] != 1:
        raise ValueError('Unsupported publication marker schema')
    for field in ('transaction_id', 'generation', 'run_id'):
        _digest(value[field], field)
    _execution_id(value['execution_id'])
    if value['root'] != str(root):
        raise ValueError('Publication marker root mismatch')
    if value['phase'] not in ('pending', 'committed'):
        raise ValueError('Unknown publication marker phase')
    for field in ('original', 'candidate'):
        if value[field] is not None:
            _validate_identity(value[field])
    if value['phase'] == 'committed':
        candidate = value['candidate']
        if candidate is None or (candidate['schema_version'], candidate['run_id'],
                candidate['execution_id'], candidate['publication_transaction_id']) != (
                2, value['run_id'], value['execution_id'], value['transaction_id']):
            raise ValueError('Committed publication marker identity mismatch')
    return value


def publication_gate_before(root):
    """Capture the reader generation; pending never admits legacy fallback."""
    marker = read_publication_marker(root)
    if marker is not None and marker['phase'] != 'committed':
        raise ValueError('Publication transaction is pending; use another output directory')
    try:
        _safe_path(_root(root), OWNER_PATH).read_bytes()
    except FileNotFoundError:
        pass
    else:
        raise ValueError('Publication has an unresolved owner fence')
    return marker


def publication_gate_after(root, before, manifest=None):
    after = publication_gate_before(root)
    _check_publication_generation(root, before, after, manifest)


def _check_publication_generation(root, before, after, manifest):
    if after != before:
        raise ValueError('Publication generation changed during verification')
    if manifest is None:
        if after is not None:
            raise ValueError('Committed marker has no verified publication')
        return
    if manifest.schema_version == 2:
        if after is None or after['candidate'] != _identity(manifest, _root(root)):
            raise ValueError('Schema 2 publication lacks its matching committed marker')
    elif after is not None:
        raise ValueError('Historical manifest cannot replace a transaction publication')


def _owned_entry_gate_before(root, transaction):
    """Private prior-generation gate while the exact new owner validates entry."""
    root = _root(root)
    context = _ENTERING.get(id(transaction))
    if (type(transaction) is not PublicationTransaction or context is None
            or context[0] is not transaction or context[1] != root
            or transaction.root != root or not transaction._entered
            or transaction._committed or transaction._pending is not None
            or transaction._token != context[2] or id(transaction) in _ACTIVE
            or transaction._owner != _safe_path(root, OWNER_PATH)
            or transaction._owner.read_bytes() != context[3]
            or canonical_json(dict(transaction_id=transaction.transaction_id,
                root=str(root), token=transaction._token)).encode('utf-8') != context[3]):
        raise ValueError('Exact owned pre-pending entry context required')
    marker = read_publication_marker(root)
    if marker is not None and marker['phase'] != 'committed':
        raise ValueError('Publication transaction is pending; use another output directory')
    return marker


def _owned_entry_gate_after(root, before, manifest, transaction):
    after = _owned_entry_gate_before(root, transaction)
    _check_publication_generation(root, before, after, manifest)


def _assert_active(root, transaction):
    root = _root(root)
    active = _ACTIVE.get(id(transaction))
    if (type(transaction) is not PublicationTransaction or active is None
            or active[0] is not transaction or active[1] != root
            or active[2] != transaction._token or transaction._committed):
        raise ValueError('An exact active publication transaction token is required')
    if transaction._owner.read_bytes() != active[3]:
        raise ValueError('Publication transaction ownership changed')
    marker = read_publication_marker(root)
    if marker != active[4] or marker['phase'] != 'pending':
        raise ValueError('Active publication transaction marker changed')
    if (transaction.transaction_id, transaction.run_id, transaction.execution_id) != (
            marker['transaction_id'], marker['run_id'], marker['execution_id']):
        raise ValueError('Publication transaction token identity changed')
    return marker


def verify_publication_candidate(root, transaction, manifest=None):
    """Full writer-only verification; returns data, never a public SUCCESS.

    An invalid scientific publication is checked structurally with this same
    exact active token, and remains INVALID for every public reader.
    """
    marker = _assert_active(root, transaction)
    from .legacy_result_adapter import _verified_publication_content
    candidate, snapshot = _verified_publication_content(root, manifest, transaction=transaction)
    if (candidate.schema_version, candidate.publication_transaction_id,
            candidate.run_id, candidate.execution_id) != (
            2, marker['transaction_id'], marker['run_id'], marker['execution_id']):
        raise ValueError('Candidate publication transaction identity mismatch')
    _assert_active(root, transaction)
    return candidate, snapshot


def _assert_report_rebuild_entry(root, transaction):
    """Authorize only the exact owner during its pre-pending entry interval."""
    root = _root(root)
    context = _ENTRY.get(id(transaction))
    if (type(transaction) is not PublicationTransaction or context is None
            or context[0] is not transaction or context[1] != root
            or transaction.root != root or not transaction._entered
            or transaction._owner != _safe_path(root, OWNER_PATH)
            or context[2] != transaction._token or transaction._committed
            or transaction._pending is not None
            or id(transaction) in _ACTIVE):
        raise ValueError('An exact owned report rebuild entry context is required')
    if transaction._owner.read_bytes() != context[3]:
        raise ValueError('Report rebuild entry ownership changed')
    if canonical_json(dict(transaction_id=transaction.transaction_id,
            root=str(root), token=transaction._token)).encode('utf-8') != context[3]:
        raise ValueError('Report rebuild entry transaction identity changed')
    if _safe_path(root, MARKER_PATH).read_bytes() != context[4]:
        raise ValueError('Report rebuild entry marker changed')
    _owned_entry_gate_after(root, context[5], context[6], transaction)
    return context[7]


def _admit_standalone_report_rebuild(transaction, owner_bytes):
    """Reuse every content check, deferring only absent typed rendered files."""
    root = transaction.root
    current = ArtifactManifest.from_dict(json.loads(
        _safe_path(root, 'manifest/artifact_manifest.json').read_text(encoding='utf-8'),
        object_pairs_hook=_unique_object, parse_constant=_reject_constant))
    gate = transaction._previous_marker
    _owned_entry_gate_after(root, gate, current, transaction)
    if current.schema_version != 2 or gate is None:
        raise ValueError('Report rebuild requires a bound committed generation')
    missing = frozenset(record.relative_path for record in current.artifacts
        if record.analysis_id == 'publication_control'
        and record.relative_path in _RENDERED_STANDALONE_PATHS
        and not _safe_path(root, record.relative_path).exists())
    if not missing:
        raise ValueError('No absent typed standalone rendered report to rebuild')
    marker_bytes = _safe_path(root, MARKER_PATH).read_bytes()
    _ENTRY[id(transaction)] = (transaction, root, transaction._token, owner_bytes,
                               marker_bytes, gate, current, missing)
    try:
        from .legacy_result_adapter import _verified_publication_content
        _verified_publication_content(root, current, _report_rebuild=transaction)
        _assert_report_rebuild_entry(root, transaction)
    finally:
        _ENTRY.pop(id(transaction), None)


def _enter_standalone_report_rebuild(transaction):
    """Private coordinator entry; public construction/entry remains strict."""
    if type(transaction) is not PublicationTransaction:
        raise ValueError('Exact publication transaction required')
    return transaction._enter(_report_rebuild=transaction)


class PublicationTransaction:
    """Snapshot controls before pending; restore all paths on an exception.

    Extra controls can be registered at construction or via capture_paths()
    before their first mutation. External final reports are explicitly allowed
    through capture_paths(); root-relative controls always reject links.
    """

    def __init__(self, root, provenance=None, *, run_id=None, execution_id=None,
                 control_paths=(), control_folders=()):
        self.root = _root(root)
        self.run_id = provenance.run_id if provenance is not None else run_id
        self.execution_id = provenance.execution_id if provenance is not None else execution_id
        _digest(self.run_id, 'run_id')
        _execution_id(self.execution_id)
        self.transaction_id = secrets.token_hex(32)
        self._token = secrets.token_hex(32)
        self._owner = _safe_path(self.root, OWNER_PATH)
        self._paths = {}
        self._folders = set()
        self._extra_paths = tuple(control_paths)
        self._extra_folders = tuple(control_folders)
        self._committed = False
        self._entered = False
        self.rollback_errors = []
        self._original = None
        self._previous_marker = None
        self._pending = None
        self._attempted_commit = None
        self._retain_owner = False

    def _control_path(self, value):
        path = Path(value)
        if not path.is_absolute():
            return _safe_path(self.root, path)
        from .artifact_manifest import _no_links
        _no_links(path)
        if '..' in path.parts:
            raise ValueError('Control path traversal is not allowed')
        if path == self.root or path in self.root.parents:
            raise ValueError('Control path cannot be the analysis root or its ancestor')
        return path

    def _capture(self, value):
        path = self._control_path(value)
        if path in (_safe_path(self.root, MARKER_PATH), self._owner):
            raise ValueError('Publication ownership/marker cannot enter rollback controls')
        if path not in self._paths:
            try:
                self._paths[path] = path.read_bytes()
            except FileNotFoundError:
                self._paths[path] = None

    def _inventory(self, folder):
        """Do not traverse links; enumeration errors are observable."""
        if not folder.exists():
            return []
        from .artifact_manifest import _no_links
        _no_links(folder)
        paths = []
        for child in sorted(folder.iterdir(), key=lambda p: str(p)):
            _no_links(child)
            info = child.lstat()
            if stat.S_ISDIR(info.st_mode):
                paths.extend(self._inventory(child))
            else:
                paths.append(child)
        return paths

    def capture_paths(self, paths=(), *, folders=()):
        """Capture additional controls BEFORE writing them; return self."""
        _assert_active(self.root, self)
        for path in paths:
            self._capture(path)
        for value in folders:
            folder = self._control_path(value)
            # Only publication folders: never capture immutable/numerical evidence.
            if folder == self.root or self.root / 'manifest' in (folder, *folder.parents):
                raise ValueError('Cannot capture manifest/history or the entire analysis root')
            self._folders.add(folder)
            for path in self._inventory(folder):
                self._capture(path)
        return self

    def __enter__(self):
        return self._enter()

    def _enter(self, *, _report_rebuild=None):
        if _report_rebuild is not None and _report_rebuild is not self:
            raise ValueError('Exact report rebuild entry transaction required')
        if self._entered:
            raise ValueError('Publication transaction cannot be reentered')
        self._entered = True
        self._owner.parent.mkdir(exist_ok=True)
        owner_bytes = canonical_json(dict(transaction_id=self.transaction_id,
            root=str(self.root), token=self._token)).encode('utf-8')
        descriptor = os.open(self._owner, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(owner_bytes)
                stream.flush()
                os.fsync(stream.fileno())
            _ENTERING[id(self)] = (self, self.root, self._token, owner_bytes)
            self._previous_marker = _owned_entry_gate_before(self.root, self)
            if (self.root / 'manifest/artifact_manifest.json').exists():
                from .legacy_result_adapter import _verified_publication_content
                try:
                    original, _ = _verified_publication_content(self.root)
                    _owned_entry_gate_after(self.root, self._previous_marker, original, self)
                except ValueError:
                    if _report_rebuild is None:
                        raise
                    _admit_standalone_report_rebuild(self, owner_bytes)
                    # The prior bundle is intentionally not trusted for
                    # rollback.  A failed recovery therefore remains pending;
                    # only a fully verified new candidate can commit.
                    self._original = None
                else:
                    self._original = _identity(original, self.root)
            elif self._previous_marker is not None:
                raise ValueError('Committed marker has no authoritative manifest')
            for path in (*DEFAULT_CONTROL_PATHS, *self._extra_paths):
                self._capture(path)
            for value in (*DEFAULT_CONTROL_FOLDERS, *self._extra_folders):
                folder = self._control_path(value)
                if folder == self.root or self.root / 'manifest' in (folder, *folder.parents):
                    raise ValueError('Cannot capture manifest/history or the entire analysis root')
                self._folders.add(folder)
                for path in self._inventory(folder):
                    self._capture(path)
            self._pending = dict(schema_version=1, transaction_id=self.transaction_id,
                generation=secrets.token_hex(32), root=str(self.root), run_id=self.run_id,
                execution_id=self.execution_id, phase='pending', original=self._original,
                candidate=None)
            atomic_write_json(_safe_path(self.root, MARKER_PATH), self._pending)
            _ACTIVE[id(self)] = (self, self.root, self._token, owner_bytes, self._pending)
            return self
        except BaseException as exc:
            try:
                if self._owner.read_bytes() == owner_bytes:
                    self._owner.unlink()
            except BaseException as secondary:
                _diagnostic(exc, f'Publication owner cleanup failed: {secondary}')
            raise
        finally:
            _ENTERING.pop(id(self), None)

    def commit(self):
        manifest, _ = verify_publication_candidate(self.root, self)
        candidate = _identity(manifest, self.root)
        record = dict(self._pending, phase='committed', generation=secrets.token_hex(32),
                      candidate=candidate)
        _assert_active(self.root, self)
        # Keep the intended identity independent of the writer's argument.
        self._attempted_commit = json.loads(canonical_json(record))
        atomic_write_json(_safe_path(self.root, MARKER_PATH), record)
        active = _ACTIVE.get(id(self))
        if (active is None or active[0] is not self or active[1] != self.root
                or active[2] != self._token or self._owner.read_bytes() != active[3]
                or read_publication_marker(self.root) != self._attempted_commit):
            raise ValueError('Commit ownership or attempted marker changed')
        # Matching retained ownership is a durable reader fence. Its release is
        # part of commit and errors remain primary publication failures.
        try:
            self._owner.unlink()
        except BaseException as primary:
            try:
                self._owner.read_bytes()
            except FileNotFoundError:
                self.owner_release_uncertain = True
                _diagnostic(primary, 'Owner release raised after removal; ownership is uncertain')
            except BaseException as secondary:
                self.owner_release_uncertain = True
                _diagnostic(primary, 'Owner release state is uncertain', secondary=secondary)
            raise
        self._committed = True
        _ACTIVE.pop(id(self), None)
        return manifest

    def _error(self, action, path, exc):
        self.rollback_errors.append(f'{action} {path}: {type(exc).__name__}: {exc}')

    def _rollback(self):
        try:
            if not self._owner.exists() or self._owner.read_bytes() != (
                    _ACTIVE.get(id(self), (None, None, None, None))[3]):
                self._error('ownership', self._owner,
                            ValueError('Publication owner changed or was released'))
                return
            marker = read_publication_marker(self.root)
            if marker != self._pending and marker != self._attempted_commit:
                self._retain_owner = True
                self._error('ownership', MARKER_PATH,
                            ValueError('Publication marker is neither pending nor exact attempted commit'))
                return
        except BaseException as exc:
            self._retain_owner = True
            self._error('ownership', self._owner, exc)
            return
        # Reinstate pending first if an injected writer raised after replacement.
        try:
            if read_publication_marker(self.root) != self._pending:
                atomic_write_json(_safe_path(self.root, MARKER_PATH), self._pending)
        except BaseException as exc:
            self._error('pending', MARKER_PATH, exc)
            # If reinstall failed after replacement, pending may already be
            # durable. Otherwise keep ownership as the cross-process fence.
            try:
                self._retain_owner = read_publication_marker(self.root) != self._pending
            except BaseException:
                self._retain_owner = True
        paths = set(self._paths)
        for folder in sorted(self._folders, key=str):
            try:
                paths.update(self._inventory(folder))
            except BaseException as exc:
                self._error('enumerate', folder, exc)
        for path in sorted(paths, key=str):
            try:
                path = self._control_path(path)
                original = self._paths.get(path)
                if original is None:
                    path.unlink(missing_ok=True)
                else:
                    try:
                        same = path.read_bytes() == original
                    except FileNotFoundError:
                        same = False
                    if not same:
                        atomic_write_bytes(path, original)
            except BaseException as exc:
                self._error('restore', path, exc)
        # Only a fully verified prior publication may regain trust. A failed
        # first publication stays pending even after complete control removal.
        if not self.rollback_errors and self._original is not None:
            try:
                from .legacy_result_adapter import _verified_publication_content
                manifest, _ = _verified_publication_content(self.root)
                if _identity(manifest, self.root) != self._original:
                    raise ValueError('Restored publication identity differs from original')
                if read_publication_marker(self.root) != self._pending:
                    raise ValueError('Rollback publication marker ownership changed')
                path = _safe_path(self.root, MARKER_PATH)
                if self._previous_marker is None:
                    path.unlink()
                else:
                    atomic_write_json(path, self._previous_marker)
            except BaseException as exc:
                self._error('original verification/marker restore', MARKER_PATH, exc)

    def __exit__(self, exc_type, exc, traceback):
        if self._committed and exc is None:
            return False
        primary = exc
        if primary is None:
            primary = ValueError('Publication transaction exited without commit')
        self._rollback()
        active = _ACTIVE.pop(id(self), None)
        try:
            if self._owner.exists() and not self._retain_owner:
                if active is None or self._owner.read_bytes() != active[3]:
                    raise ValueError('Publication owner changed; preserved')
                self._owner.unlink()
        except BaseException as secondary:
            self._error('owner cleanup', self._owner, secondary)
        for diagnostic in self.rollback_errors:
            _diagnostic(primary, 'Publication rollback: ' + diagnostic)
        if exc is None:
            raise primary
        return False
