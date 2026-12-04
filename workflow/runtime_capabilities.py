"""Scope-aware runtime capability and project execution gates."""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping

class TaskScope(str, Enum): GLOBAL_RUNTIME = "GLOBAL_RUNTIME"; PROJECT = "PROJECT"
class CapabilityStatus(str, Enum): UNKNOWN="UNKNOWN"; CHECKING="CHECKING"; INSTALLING="INSTALLING"; READY="READY"; FAILED="FAILED"; STALE="STALE"

@dataclass(frozen=True)
class RuntimeEnvironmentKey:
    distribution: str | None = None
    linux_user: str | None = None
    conda_root: str | None = None
    environment_name: str | None = None
    compatibility_generation: str = "v0.6.43"
    platform: str | None = None
    backend: str | None = None
    gromacs: tuple | None = None
    python: tuple | None = None
    tools: tuple[tuple[str, tuple | None], ...] = ()

@dataclass
class RuntimeCapabilityRegistry:
    capabilities: dict[str, CapabilityStatus] = field(default_factory=lambda: {name: CapabilityStatus.UNKNOWN for name in ("WSL2","AMBERTOOLS","ACPYPE_GAFF2","MCPB","GROMACS","QM_ENGINE")})
    _observations: dict[str, tuple[RuntimeEnvironmentKey, int]] = field(default_factory=dict, init=False)
    _generation: int = field(default=0, init=False)

    def begin_check(self, name: str, identity: RuntimeEnvironmentKey) -> int:
        name = name.upper()
        self._generation += 1
        self._observations[name] = identity, self._generation
        self.capabilities[name] = CapabilityStatus.CHECKING
        return self._generation

    def publish_check(
        self, name: str, identity: RuntimeEnvironmentKey, generation: int, status: CapabilityStatus,
    ) -> bool:
        name = name.upper()
        if self._observations.get(name) != (identity, generation):
            return False
        self.capabilities[name] = status
        return True

    def invalidate(self, name: str) -> None:
        name = name.upper()
        old = self._observations.pop(name, None)
        if old is not None or self.status(name) != CapabilityStatus.UNKNOWN:
            self.capabilities[name] = CapabilityStatus.STALE

    def status(self, name: str, identity: RuntimeEnvironmentKey | None = None) -> CapabilityStatus:
        name = str(name).upper()
        status = self.capabilities.get(name, CapabilityStatus.UNKNOWN)
        if identity is None or status in {CapabilityStatus.UNKNOWN, CapabilityStatus.STALE}:
            return status
        observed = self._observations.get(name)
        return status if observed is not None and observed[0] == identity else CapabilityStatus.STALE
    def can_start_task(self, required: tuple[str, ...] = ()) -> bool: return all(self.status(name) == CapabilityStatus.READY for name in required)
    def can_edit_project(self) -> bool: return True

def can_edit_project(_registry: RuntimeCapabilityRegistry | None = None) -> bool: return True
def can_start_task(registry: RuntimeCapabilityRegistry, task_type: str, requirements: Mapping[str, tuple[str, ...]] | None = None) -> bool:
    # Unknown tasks must not inherit an empty (therefore satisfied) dependency list.
    if requirements is None or task_type not in requirements:
        return False
    required = requirements[task_type]
    if not isinstance(required, (tuple, list)) or not all(
        isinstance(name, str) and name.strip() for name in required
    ):
        return False
    return registry.can_start_task(tuple(required))
