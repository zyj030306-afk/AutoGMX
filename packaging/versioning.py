"""Transactional synchronization of the release version metadata."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


_VERSION_RE = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")
_PROJECT_SECTION_RE = re.compile(r"(?ms)^\[project\][ \t]*\r?$\n(?P<body>.*?)(?=^\[|\Z)")
_PROJECT_VERSION_RE = re.compile(r'(?m)^version[ \t]*=[ \t]*"(?P<value>[^"\r\n]+)"[ \t]*\r?$')


class VersionSyncError(RuntimeError):
    """Raised when a version request or transactional synchronization is invalid."""


@dataclass(frozen=True)
class VersionIssue:
    path: str
    field: str
    expected: str
    actual: str


@dataclass(frozen=True)
class VersionCheck:
    version: str
    issues: tuple[VersionIssue, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.issues


@dataclass(frozen=True)
class _Binding:
    path: str
    field: str
    pattern: re.Pattern[str]
    expected: Callable[[str], str]


_BINDINGS = (
    _Binding(
        "version.py",
        "__version__",
        re.compile(r'(?m)^__version__[ \t]*=[ \t]*"(?P<value>[^"\r\n]+)"[ \t]*\r?$'),
        lambda version: version,
    ),
    _Binding(
        "packaging/installer.iss",
        "AppVersion",
        re.compile(r'(?m)^[ \t]*#define[ \t]+AppVersion[ \t]+"(?P<value>[^"\r\n]+)"[ \t]*\r?$'),
        lambda version: version,
    ),
    _Binding(
        "packaging/installer.nsi",
        "APP_VERSION",
        re.compile(r'(?m)^[ \t]*!define[ \t]+APP_VERSION[ \t]+"(?P<value>[^"\r\n]+)"[ \t]*\r?$'),
        lambda version: version,
    ),
    _Binding(
        "workflow/runtime_capabilities.py",
        "RuntimeEnvironmentKey.compatibility_generation",
        re.compile(
            r'(?m)^[ \t]*compatibility_generation[ \t]*:[ \t]*str[ \t]*=[ \t]*"v(?P<value>[^"\r\n]+)"[ \t]*\r?$'
        ),
        lambda version: f"v{version}",
    ),
)
_PROJECT_BINDING = _Binding("pyproject.toml", "project.version", _PROJECT_VERSION_RE, lambda version: version)
_ALL_BINDINGS = (_BINDINGS[0], _PROJECT_BINDING, *_BINDINGS[1:])
_MAX_JSON_ISSUES = 20
_MAX_JSON_VALUE_LENGTH = 160


class _BoundedArgumentParser(argparse.ArgumentParser):
    """Turn parser failures into errors handled by the bounded JSON CLI path."""

    def error(self, message: str) -> None:
        raise VersionSyncError(message)


def validate_release_version(value: str) -> str:
    """Return a caller-supplied ``X.Y.Z`` release version or raise an error."""
    if not isinstance(value, str) or not _VERSION_RE.fullmatch(value):
        raise VersionSyncError("release version must be exactly X.Y.Z with numeric components")
    return value


def _relative(path: str) -> str:
    return path.replace("\\", "/")


def _read_text(root: Path, path: str) -> str:
    target = root / path
    try:
        return target.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise VersionSyncError(f"{_relative(path)} cannot be read: {exc}") from exc


def _project_matches(text: str) -> list[re.Match[str]]:
    sections = list(_PROJECT_SECTION_RE.finditer(text))
    if len(sections) != 1:
        return []
    section = sections[0]
    body = section.group("body")
    offset = section.start("body")
    return [_OffsetMatch(match, offset) for match in _PROJECT_VERSION_RE.finditer(body)]


class _OffsetMatch:
    """A match view whose spans point into the complete pyproject document."""

    def __init__(self, match: re.Match[str], offset: int) -> None:
        self._match = match
        self._offset = offset

    def group(self, name: str) -> str:
        return self._match.group(name)

    def start(self, name: str) -> int:
        return self._offset + self._match.start(name)

    def end(self, name: str) -> int:
        return self._offset + self._match.end(name)


def _matches(binding: _Binding, text: str) -> list[re.Match[str] | _OffsetMatch]:
    if binding is _PROJECT_BINDING:
        return _project_matches(text)
    return list(binding.pattern.finditer(text))


def _single_value(root: Path, binding: _Binding) -> tuple[str, str, re.Match[str] | _OffsetMatch]:
    text = _read_text(root, binding.path)
    matches = _matches(binding, text)
    if len(matches) != 1:
        raise VersionSyncError(
            f"{_relative(binding.path)} must contain exactly one {binding.field} definition; found {len(matches)}"
        )
    match = matches[0]
    value = match.group("value")
    try:
        validate_release_version(value)
    except VersionSyncError as exc:
        raise VersionSyncError(f"{_relative(binding.path)} {binding.field} is invalid: {value!r}") from exc
    return text, value, match


def authoritative_version(root: Path) -> str:
    """Read the sole version authority from ``version.py``."""
    _, value, _ = _single_value(Path(root), _BINDINGS[0])
    return value


def _contract_issue(root: Path, binding: _Binding) -> VersionIssue | None:
    try:
        _, value, _ = _single_value(root, binding)
    except VersionSyncError:
        return VersionIssue(_relative(binding.path), binding.field, "single valid X.Y.Z", "missing or invalid")
    return None if value else VersionIssue(_relative(binding.path), binding.field, "single valid X.Y.Z", "missing or invalid")


def check_version_consistency(root: Path, *, require_release_notes: bool = True) -> VersionCheck:
    """Check all active release metadata against the ``version.py`` authority."""
    root = Path(root)
    try:
        version = authoritative_version(root)
    except VersionSyncError:
        version_issue = _contract_issue(root, _BINDINGS[0])
        return VersionCheck("", (version_issue,) if version_issue else ())

    issues: list[VersionIssue] = []
    for binding in _ALL_BINDINGS[1:]:
        try:
            _, actual, _ = _single_value(root, binding)
        except VersionSyncError:
            issues.append(
                VersionIssue(_relative(binding.path), binding.field, binding.expected(version), "missing or invalid")
            )
            continue
        expected = binding.expected(version)
        if actual != version:
            # The runtime binding stores its leading ``v`` outside the captured value.
            issues.append(VersionIssue(_relative(binding.path), binding.field, expected, binding.expected(actual)))

    if require_release_notes:
        note = root / "docs" / "releases" / f"v{version}.md"
        if not note.is_file():
            issues.append(
                VersionIssue(_relative(str(Path("docs") / "releases" / note.name)), "release_notes", "present", "missing")
            )
    return VersionCheck(version, tuple(issues))


def format_issues(check: VersionCheck) -> str:
    """Render bounded, field-specific consistency failures for people and callers."""
    if check.ok:
        return "PASS"
    return "\n".join(
        f"{issue.path} [{issue.field}]: expected {issue.expected}; actual {issue.actual}"
        for issue in check.issues
    )


def _release_note_path(root: Path, version: str) -> Path:
    return root / "docs" / "releases" / f"v{version}.md"


def _write_sibling(path: Path, data: bytes, mode: int) -> Path:
    descriptor, temporary = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.versioning-",
        suffix=".tmp",
    )
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, mode)
    except BaseException:
        try:
            os.close(descriptor)
        except OSError:
            pass
        Path(temporary).unlink(missing_ok=True)
        raise
    return Path(temporary)


def _cleanup(paths: list[Path]) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _replace_with_retry(source: Path, target: Path, *, attempts: int = 8) -> None:
    """Retry short Windows file locks without weakening transactional rollback."""

    limit = max(1, int(attempts))
    for attempt in range(limit):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt + 1 >= limit:
                raise
            time.sleep(0.025 * (attempt + 1))


def set_release_version(root: Path, value: str) -> VersionCheck:
    """Synchronize all mutable release fields using an all-or-rollback transaction."""
    root = Path(root)
    version = validate_release_version(value)
    note = _release_note_path(root, version)
    if not note.is_file():
        raise VersionSyncError(f"target release notes must exist before writing: {_relative(str(note.relative_to(root)))}")

    rendered: list[tuple[Path, bytes, bytes, int]] = []
    for binding in _ALL_BINDINGS:
        text, _current, match = _single_value(root, binding)
        target = root / binding.path
        try:
            mode = stat.S_IMODE(target.stat().st_mode)
        except OSError as exc:
            raise VersionSyncError(f"{_relative(binding.path)} permissions cannot be read: {exc}") from exc
        updated = text[: match.start("value")] + version + text[match.end("value") :]
        encoded = updated.encode("utf-8")
        original = text.encode("utf-8")
        if encoded != original:
            rendered.append((target, original, encoded, mode))

    temporaries: list[Path] = []
    backups: list[Path] = []
    replacements: list[tuple[Path, Path, Path]] = []
    try:
        for target, _original, updated, mode in rendered:
            temporaries.append(_write_sibling(target, updated, mode))
        for target, original, _updated, mode in rendered:
            backups.append(_write_sibling(target, original, mode))

        for (target, _original, _updated, _mode), temporary, backup in zip(rendered, temporaries, backups):
            replacements.append((target, temporary, backup))
            _replace_with_retry(temporary, target)

        check = check_version_consistency(root, require_release_notes=True)
        if not check.ok:
            raise VersionSyncError(format_issues(check))
    except BaseException as exc:
        rollback_errors: list[BaseException] = []
        for target, _temporary, backup in reversed(replacements):
            try:
                _replace_with_retry(backup, target)
            except BaseException as rollback_error:  # pragma: no cover - defensive recovery path
                rollback_errors.append(rollback_error)
        _cleanup(temporaries)
        if not rollback_errors:
            _cleanup(backups)
        detail = f"version synchronization transaction failed: {exc}"
        if rollback_errors:
            detail += f"; rollback failed: {rollback_errors[0]}"
            raise VersionSyncError(detail) from exc
        if isinstance(exc, Exception):
            raise VersionSyncError(detail) from exc
        raise
    else:
        _cleanup(backups)
    return check


def prepare_release_version(root: Path, requested_version: str | None = None) -> str:
    """Optionally set a version, then require a clean release-note-aware check."""
    root = Path(root)
    if requested_version is not None:
        set_release_version(root, requested_version)
    check = check_version_consistency(root, require_release_notes=True)
    if not check.ok:
        raise VersionSyncError(format_issues(check))
    return check.version


def _bounded(value: str) -> str:
    return value[:_MAX_JSON_VALUE_LENGTH]


def _json_result(check: VersionCheck) -> str:
    return json.dumps(
        {
            "version": _bounded(check.version),
            "status": "PASS" if check.ok else "FAIL",
            "issues": [
                {
                    "path": _bounded(issue.path),
                    "field": _bounded(issue.field),
                    "expected": _bounded(issue.expected),
                    "actual": _bounded(issue.actual),
                }
                for issue in check.issues[:_MAX_JSON_ISSUES]
            ],
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def _error_json(error: Exception) -> str:
    return json.dumps(
        {
            "version": "",
            "status": "FAIL",
            "issues": [{"path": "", "field": "error", "expected": "", "actual": _bounded(str(error))}],
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = _BoundedArgumentParser(add_help=False)
    parser.add_argument("operation", nargs="?")
    parser.add_argument("version", nargs="?")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    try:
        arguments, extra = parser.parse_known_args(argv)
        if extra or arguments.operation not in {"check", "set"}:
            raise VersionSyncError("usage: versioning.py {check|set [X.Y.Z]} [--root PATH]")
        if arguments.operation == "check" and arguments.version is not None:
            raise VersionSyncError("check does not accept a version")
        if arguments.operation == "set" and arguments.version is None:
            raise VersionSyncError("set requires an explicit X.Y.Z version")
        root = Path(arguments.root)
        check = (
            check_version_consistency(root, require_release_notes=True)
            if arguments.operation == "check"
            else set_release_version(root, arguments.version)
        )
    except Exception as exc:
        print(_error_json(exc))
        return 2
    print(_json_result(check))
    return 0 if check.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
