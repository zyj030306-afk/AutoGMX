"""Run-local exact hashes and runner-local checkpoint fingerprints.

The two registries intentionally have different semantics.  Scientific hashes
read every byte; large checkpoint fingerprints retain the existing bounded
first/middle/last strategy and serialized record.
"""

from __future__ import annotations

import hashlib
import os
import sys
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from threading import RLock
from typing import Any, Callable, Iterable, Iterator


_VALIDATION_CALLBACKS: ContextVar[tuple | None] = ContextVar("file_validation_callbacks", default=None)


@contextmanager
def file_validation_scope(cancel_check, progress=None):
    """Thread/context-local cooperative hooks for read-only evidence validation."""
    token = _VALIDATION_CALLBACKS.set((cancel_check, progress))
    try:
        yield
    finally:
        _VALIDATION_CALLBACKS.reset(token)


def _validation_checkpoint(path, done=0, total=0):
    callbacks = _VALIDATION_CALLBACKS.get()
    if callbacks is not None:
        cancel, progress = callbacks
        cancel()
        if progress is not None:
            progress(Path(path), done, total)
        cancel()


def _windows_change_time_ns(path: Path) -> int | None:
    """Read NTFS ChangeTime, which differs from Python's Windows st_ctime.

    On Windows, ``st_ctime_ns`` is the creation time and may stay fixed when
    content changes. FileBasicInfo.ChangeTime is updated by a write even when
    a caller restores the last-write timestamp, preserving checkpoint cache
    invalidation semantics.
    """
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class FileBasicInfo(ctypes.Structure):
        _fields_ = [
            ("CreationTime", ctypes.c_longlong),
            ("LastAccessTime", ctypes.c_longlong),
            ("LastWriteTime", ctypes.c_longlong),
            ("ChangeTime", ctypes.c_longlong),
            ("FileAttributes", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    create_file.restype = wintypes.HANDLE
    get_info = kernel32.GetFileInformationByHandleEx
    get_info.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    get_info.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    handle = create_file(
        str(path), 0x0080, 0x00000001 | 0x00000002 | 0x00000004,
        None, 3, 0x00000080, None,
    )
    invalid_handle = ctypes.c_void_p(-1).value
    if handle in (None, invalid_handle):
        return None
    try:
        info = FileBasicInfo()
        if not get_info(handle, 0, ctypes.byref(info), ctypes.sizeof(info)):
            return None
        return int(info.ChangeTime)
    finally:
        close_handle(handle)


def _stamp(path: Path) -> tuple[str, int, int, int, int, int, int | None]:
    resolved = Path(path).resolve()
    info = resolved.stat()
    change_time_ns = (
        _windows_change_time_ns(resolved) if os.name == "nt" else int(info.st_ctime_ns)
    )
    return (
        str(resolved), int(info.st_dev), int(info.st_ino), int(info.st_size),
        int(info.st_mtime_ns), int(info.st_ctime_ns), change_time_ns,
    )


class StrongFileIdentityRegistry:
    """Cache complete SHA-256 only while an artifact's file identity is stable."""

    def __init__(self) -> None:
        self._entries: dict[tuple[str, int, int, int, int, int, int | None], str] = {}
        self._lock = RLock()
        self.requests = 0
        self.actual_full_reads = 0
        self.cache_hits = 0
        self.bytes_read = 0

    def sha256(
        self, path: Path, *, cancel_check: Callable[[], None] | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> str:
        resolved = Path(path).resolve()
        if callable(cancel_check):
            cancel_check()
        _validation_checkpoint(resolved)
        with self._lock:
            self.requests += 1
            before = _stamp(resolved)
            cacheable = before[-1] is not None
            cached = self._entries.get(before) if cacheable else None
            if cached is not None:
                self.cache_hits += 1
                if callable(progress_callback):
                    progress_callback(before[3], before[3])
                if callable(cancel_check):
                    cancel_check()
                if _stamp(resolved) != before:
                    raise OSError(f"File changed during exact SHA-256 read: {resolved}")
                return cached
            digest = hashlib.sha256()
            count = 0
            with resolved.open("rb") as stream:
                while True:
                    _validation_checkpoint(resolved, count, before[3])
                    if callable(cancel_check):
                        cancel_check()
                    block = stream.read(1024 * 1024)
                    if not block:
                        break
                    digest.update(block)
                    count += len(block)
                    if callable(progress_callback):
                        progress_callback(count, before[3])
            self.actual_full_reads += 1
            if callable(cancel_check):
                cancel_check()
            _validation_checkpoint(resolved, count, before[3])
            self.bytes_read += count
            if _stamp(resolved) != before:
                raise OSError(f"File changed during exact SHA-256 read: {resolved}")
            value = digest.hexdigest()
            if cacheable:
                self._entries[before] = value
            return value

    def invalidate(self, paths: Iterable[Path]) -> None:
        with self._lock:
            names = {str(Path(path).resolve()) for path in paths}
            self._entries = {
                stamp: digest for stamp, digest in self._entries.items()
                if stamp[0] not in names
            }


_CURRENT_STRONG: ContextVar[StrongFileIdentityRegistry | None] = ContextVar(
    "autogmx_current_strong_file_identity", default=None,
)


@contextmanager
def strong_file_identity_scope(registry: StrongFileIdentityRegistry | None = None) -> Iterator[StrongFileIdentityRegistry]:
    registry = registry if registry is not None else StrongFileIdentityRegistry()
    token = _CURRENT_STRONG.set(registry)
    try:
        yield registry
    finally:
        _CURRENT_STRONG.reset(token)


def current_strong_file_identity() -> StrongFileIdentityRegistry | None:
    return _CURRENT_STRONG.get()


_EXACT_ANALYSIS_COMMAND: ContextVar[dict | None] = ContextVar(
    "autogmx_exact_analysis_command", default=None,
)


@contextmanager
def exact_analysis_command_scope(root: Path, source_identity: dict,
                                 source_paths: dict):
    """Opt analysis into exact inputs without changing MD/output hashing."""
    token = _EXACT_ANALYSIS_COMMAND.set({
        "root": Path(root).resolve(), "source_identity": source_identity,
        "source_paths": {role: Path(path).resolve() for role, path in source_paths.items()},
    })
    try:
        yield
    finally:
        _EXACT_ANALYSIS_COMMAND.reset(token)


def current_exact_analysis_command_scope() -> dict | None:
    return _EXACT_ANALYSIS_COMMAND.get()


def with_strong_file_identity_scope(function):
    """Give one analysis invocation a registry, preserving an outer scope."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        from analysis.fel_surface import current_fel_surface_registry, fel_surface_scope
        from analysis.plotting import current_xvg_registry, parsed_xvg_scope
        from analysis.scientific_validation import (
            current_sasa_spatial_memo, sasa_spatial_validation_scope,
        )
        from workflow.system_builder import current_index_registry, analysis_index_scope

        with ExitStack() as stack:
            for current, scope in (
                (current_strong_file_identity, strong_file_identity_scope),
                (current_sasa_spatial_memo, sasa_spatial_validation_scope),
                (current_index_registry, analysis_index_scope),
                (current_xvg_registry, parsed_xvg_scope),
                (current_fel_surface_registry, fel_surface_scope),
            ):
                if current() is None:
                    stack.enter_context(scope())
            return function(*args, **kwargs)
    return wrapped


def exact_sha256(
    path: Path, *, cancel_check: Callable[[], None] | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
) -> str:
    registry = current_strong_file_identity()
    return (registry or StrongFileIdentityRegistry()).sha256(
        Path(path), cancel_check=cancel_check,
        progress_callback=progress_callback,
    )


def invalidate_current_exact(paths: Iterable[Path]) -> None:
    registry = current_strong_file_identity()
    if registry is not None:
        registry.invalidate(paths)


def _fingerprint_one(
    path: Path, *, full_hash_limit: int, sample_size: int,
) -> tuple[dict[str, Any], int]:
    """Return the existing checkpoint record and physical bytes read."""
    resolved = Path(path).resolve()
    _validation_checkpoint(resolved)
    if not resolved.is_file():
        return {"path": str(resolved), "missing": True}, 0
    info = resolved.stat()
    digest = hashlib.sha256()
    count = 0
    if info.st_size <= full_hash_limit:
        with resolved.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                _validation_checkpoint(resolved, count, info.st_size)
                digest.update(block)
                count += len(block)
        strategy = "full"
    else:
        offsets = (
            0, max(0, info.st_size // 2 - sample_size // 2),
            max(0, info.st_size - sample_size),
        )
        with resolved.open("rb") as stream:
            for offset in offsets:
                _validation_checkpoint(resolved, count, info.st_size)
                stream.seek(offset)
                block = stream.read(sample_size)
                digest.update(offset.to_bytes(8, "little", signed=False))
                digest.update(block)
                count += len(block)
        strategy = "sampled"
    _validation_checkpoint(resolved, count, info.st_size)
    return {
        "path": str(resolved), "size": info.st_size,
        "mtime_ns": info.st_mtime_ns, "sha256": digest.hexdigest(),
        "strategy": strategy,
    }, count


class BoundedFileFingerprintRegistry:
    """Reuse unchanged checkpoint fingerprints without changing their bytes."""

    def __init__(self) -> None:
        self._entries: dict[
            tuple[tuple[str, int, int, int, int, int, int | None], int, int, str],
            dict[str, Any],
        ] = {}
        self._lock = RLock()
        self.requests = 0
        self.actual_reads = 0
        self.cache_hits = 0
        self.bytes_read = 0

    def fingerprints(
        self, paths: Iterable[Path], *, full_hash_limit: int = 64 * 1024 * 1024,
        sample_size: int = 1024 * 1024,
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        with self._lock:
            for item in paths:
                self.requests += 1
                path = Path(item).resolve()
                if not path.is_file():
                    result.append({"path": str(path), "missing": True})
                    continue
                before = _stamp(path)
                strategy = "full" if before[3] <= full_hash_limit else "sampled"
                key = (before, int(full_hash_limit), int(sample_size), strategy)
                cacheable = before[-1] is not None
                cached = self._entries.get(key) if cacheable else None
                if cached is not None:
                    self.cache_hits += 1
                    result.append(dict(cached))
                    continue
                record, count = _fingerprint_one(
                    path, full_hash_limit=full_hash_limit, sample_size=sample_size,
                )
                self.actual_reads += 1
                self.bytes_read += count
                if _stamp(path) != before:
                    raise OSError(f"File changed during checkpoint fingerprint read: {path}")
                if cacheable:
                    self._entries[key] = record
                result.append(dict(record))
        return result

    def invalidate(self, paths: Iterable[Path]) -> None:
        with self._lock:
            names = {str(Path(path).resolve()) for path in paths}
            self._entries = {
                key: record for key, record in self._entries.items()
                if key[0][0] not in names
            }
