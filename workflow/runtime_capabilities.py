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
    compatibility_generation: str = "v0.6.22"

@dataclass
class RuntimeCapabilityRegistry:
    capabilities: dict[str, CapabilityStatus] = field(default_factory=lambda: {name: CapabilityStatus.UNKNOWN for name in ("WSL2","AMBERTOOLS","ACPYPE_GAFF2","MCPB","GROMACS","QM_ENGINE")})
    def status(self, name: str) -> CapabilityStatus: return self.capabilities.get(str(name).upper(), CapabilityStatus.UNKNOWN)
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
