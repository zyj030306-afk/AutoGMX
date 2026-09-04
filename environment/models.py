"""Unified runtime-environment model and stable id generation."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any

# Validation status levels (spec section 18).
DISCOVERED = "DISCOVERED"
VALID = "VALID"
PARTIAL = "PARTIAL"
STALE = "STALE"
INVALID = "INVALID"
NEEDS_AUTH = "NEEDS_AUTH"
NEEDS_START = "NEEDS_START"
NEEDS_USER_ACTION = "NEEDS_USER_ACTION"

# Who created the environment — governs uninstall behaviour (spec section 23).
OWNERSHIP_EXTERNAL = "external"   # user's pre-existing env; never deleted by AutoGMX
OWNERSHIP_AUTOGMX = "autogmx"     # created by AutoGMX; removable only on explicit opt-in


@dataclass
class RuntimeEnvironment:
    environment_id: str
    display_name: str
    kind: str                      # windows | wsl | linux | ssh_vm | hyperv | virtualbox | vmware
    available: bool = False
    validated: bool = False
    status: str = DISCOVERED
    ownership: str = OWNERSHIP_EXTERNAL
    executable_paths: dict[str, str] = field(default_factory=dict)
    versions: dict[str, str] = field(default_factory=dict)
    distribution: str | None = None
    conda_root: str | None = None
    conda_environment: str | None = None
    host: str | None = None
    port: int | None = None
    username: str | None = None
    working_directory: str | None = None
    fingerprint: str | None = None
    validated_at: str | None = None
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RuntimeEnvironment":
        allowed = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in allowed})


def _slug(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "x"


def _short(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def make_environment_id(env: RuntimeEnvironment) -> str:
    """Deterministic id from an environment's identity (not GUI ordering)."""
    if env.kind == "windows":
        return "windows-gromacs-" + _short(env.executable_paths.get("gmx", env.display_name))
    if env.kind in {"wsl", "linux"}:
        key = f"{env.distribution}|{env.conda_root}|{env.conda_environment}"
        return f"{env.kind}-{_slug(env.distribution)}-{_slug(env.conda_environment)}-{_short(key)}"
    if env.kind in {"ssh_vm", "hyperv", "virtualbox", "vmware"}:
        key = f"{env.host}|{env.port}|{env.username}"
        return f"{env.kind}-{_slug(env.host)}-{_short(key)}"
    return f"{env.kind}-{_short(env.display_name)}"
