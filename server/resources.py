"""Fail-closed resource lookup for source and frozen AutoGMX builds."""

from __future__ import annotations

import os
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Iterable, Literal

ResourceKind = Literal["file", "directory"]


def _resolved_directory(raw: Path | str) -> Path:
    root = Path(raw).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(str(raw))
    return root


def resource_roots(
    anchor: Path | None = None,
    extra: Iterable[Path | str] = (),
) -> tuple[Path, ...]:
    """Return the deterministic set of approved resource roots.

    Explicit roots are searched first.  A PyInstaller extraction root is then
    preferred over source-tree locations so a frozen executable cannot
    accidentally read a developer checkout on the host.
    """

    requested: list[Path | str] = [*extra]
    if anchor is not None:
        requested.append(anchor)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        requested.append(str(meipass))
    else:
        # A frozen executable must be self-contained.  Falling through to an
        # adjacent source checkout can hide an incomplete PyInstaller bundle
        # and makes resource selection depend on the target host.
        source_server = Path(__file__).resolve().parent
        requested.extend((source_server, source_server.parent))

    result: list[Path] = []
    seen: set[Path] = set()
    for raw in requested:
        # Explicit/anchor/frozen roots are configuration, not hints.  A typo
        # or a file masquerading as a root must not silently expose a lower
        # priority namespace.
        root = _resolved_directory(raw)
        if root not in seen:
            seen.add(root)
            result.append(root)
    return tuple(result)


def _relative_resource_path(relative: str | Path) -> Path:
    raw = str(relative)
    normalized = raw.replace("\\", "/")
    lexical_parts = normalized.split("/")
    portable = PurePosixPath(normalized)
    windows = PureWindowsPath(raw)
    if (
        not raw
        or portable.is_absolute()
        or windows.is_absolute()
        or bool(windows.drive)
        or any(part in {"", ".", ".."} for part in lexical_parts)
    ):
        raise ValueError(f"resource path must be a non-empty relative path: {relative!r}")
    return Path(*portable.parts)


def locate_resource(
    relative: str | Path,
    *,
    anchor: Path | None = None,
    extra: Iterable[Path | str] = (),
    expected: ResourceKind = "file",
) -> Path:
    """Locate ``relative`` only below approved roots and with the right type.

    Resolution is physical: a symlinked parent or target which leaves its
    approved root is rejected rather than followed as a fallback.
    """

    if expected not in {"file", "directory"}:
        raise ValueError(f"unsupported resource type: {expected!r}")
    requested = _relative_resource_path(relative)
    for root in resource_roots(anchor, extra):
        lexical = root / requested
        ancestor = root
        for part in requested.parts[:-1]:
            ancestor = ancestor / part
            if not os.path.lexists(ancestor):
                break
            try:
                resolved_ancestor = ancestor.resolve(strict=True)
                resolved_ancestor.relative_to(root)
            except (FileNotFoundError, OSError, RuntimeError, ValueError) as exc:
                raise ValueError(
                    f"resource ancestor is unsafe or escapes approved root: {relative!r}"
                ) from exc
            if not resolved_ancestor.is_dir():
                raise FileNotFoundError(
                    f"resource ancestor is not an approved directory: {relative}"
                )
        try:
            candidate = lexical.resolve(strict=False)
        except (OSError, RuntimeError):
            raise ValueError(f"resource path cannot be resolved safely: {relative!r}")
        try:
            candidate.relative_to(root)
        except ValueError:
            raise ValueError(f"resource path escapes approved root: {relative!r}")
        if expected == "file" and candidate.is_file():
            return candidate
        if expected == "directory" and candidate.is_dir():
            return candidate
        # A higher-priority root that contains the name must not be silently
        # bypassed because it has the wrong type or is a broken symlink.
        if candidate.exists() or os.path.lexists(lexical):
            raise FileNotFoundError(
                f"resource exists but is not an approved {expected}: {relative}"
            )
    raise FileNotFoundError(f"{expected} resource not found in approved roots: {relative}")


__all__ = ["ResourceKind", "locate_resource", "resource_roots"]
