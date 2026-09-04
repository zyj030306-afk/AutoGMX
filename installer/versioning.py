"""Dependency-free version parsing used by the bootstrap compatibility scan.

The installer cannot assume that :mod:`packaging` is installed yet.  This
module therefore implements the small, explicit subset needed for interpreter,
GROMACS, CUDA and toolchain policy without ever comparing version strings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import total_ordering


_VERSION_RE = re.compile(
    r"(?<!\d)(?P<release>\d+(?:\.\d+){0,3})"
    r"(?P<suffix>(?:[-_.]?(?:dev|a|alpha|b|beta|rc|pre)\d*)?(?:[-+_.][0-9A-Za-z.-]+)?)?",
    re.IGNORECASE,
)
_PRECEDENCE = {"dev": 0, "a": 1, "alpha": 1, "b": 2, "beta": 2, "pre": 3, "rc": 3}


@total_ordering
@dataclass(frozen=True)
class ParsedVersion:
    """Comparable normalized version with conservative pre-release handling."""

    release: tuple[int, ...]
    prerelease_rank: int = 4
    prerelease_number: int = 0
    raw: str = ""

    def _key(self) -> tuple[tuple[int, ...], int, int]:
        padded = self.release + (0,) * (4 - len(self.release))
        return padded[:4], self.prerelease_rank, self.prerelease_number

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, ParsedVersion):
            return NotImplemented
        return self._key() < other._key()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, ParsedVersion) and self._key() == other._key()

    @property
    def major(self) -> int:
        return self.release[0]

    @property
    def minor(self) -> int:
        return self.release[1] if len(self.release) > 1 else 0

    @property
    def is_prerelease(self) -> bool:
        return self.prerelease_rank < 4


def parse_version(value: str | None) -> ParsedVersion | None:
    """Parse versions such as ``3.14.0rc1`` and ``2025.1-custom`` safely."""
    match = _VERSION_RE.search(value or "")
    if not match:
        return None
    release = tuple(int(part) for part in match.group("release").split("."))
    suffix = (match.group("suffix") or "").lower().lstrip("-_.")
    prerelease_rank = 4
    prerelease_number = 0
    pre = re.match(r"(dev|alpha|a|beta|b|pre|rc)(\d*)", suffix)
    if pre:
        prerelease_rank = _PRECEDENCE[pre.group(1)]
        prerelease_number = int(pre.group(2) or 0)
    return ParsedVersion(release, prerelease_rank, prerelease_number, match.group(0))


def version_at_least(value: str | None, minimum: str) -> bool:
    detected = parse_version(value)
    required = parse_version(minimum)
    return bool(detected is not None and required is not None and detected >= required)
