"""Register, select and resolve runtime environments (persisted, reusable)."""

from __future__ import annotations

from pathlib import Path

from .models import (
    OWNERSHIP_AUTOGMX, OWNERSHIP_EXTERNAL, RuntimeEnvironment, make_environment_id,
)
from .persistence import ROLES, load_store, save_store


class EnvironmentManager:
    """Owns the user-level environment registry and the per-role selection."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._store = load_store(path)

    # --- registration -----------------------------------------------------
    def register(self, env: RuntimeEnvironment, *, ownership: str | None = None) -> str:
        """Record an environment (assigning a stable id) and persist. Returns the id."""
        if not env.environment_id:
            env.environment_id = make_environment_id(env)
        if ownership is not None:
            env.ownership = ownership
        self._store["environments"][env.environment_id] = env.to_dict()
        self._save()
        return env.environment_id

    def unregister(self, environment_id: str) -> str | None:
        """Remove only the AutoGMX record — never the actual environment.

        Returns the removed environment's ownership, or None if it wasn't found.
        Any role selecting it is reset.
        """
        record = self._store["environments"].pop(environment_id, None)
        if record is None:
            return None
        for role in ROLES:
            key = f"{role}_environment_id"
            if self._store["selected"].get(key) == environment_id:
                self._store["selected"][key] = None
        self._save()
        return str(record.get("ownership", OWNERSHIP_EXTERNAL))

    # --- queries ----------------------------------------------------------
    def list(self, kind: str | None = None) -> list[RuntimeEnvironment]:
        envs = [RuntimeEnvironment.from_dict(v) for v in self._store["environments"].values()]
        return [e for e in envs if kind is None or e.kind == kind]

    def get(self, environment_id: str) -> RuntimeEnvironment | None:
        record = self._store["environments"].get(environment_id)
        return RuntimeEnvironment.from_dict(record) if record else None

    def is_removable_on_uninstall(self, environment_id: str) -> bool:
        """Only AutoGMX-created environments may be deleted (with explicit opt-in)."""
        record = self._store["environments"].get(environment_id)
        return bool(record) and record.get("ownership") == OWNERSHIP_AUTOGMX

    # --- selection --------------------------------------------------------
    def select(self, role: str, environment_id: str | None) -> None:
        if role not in ROLES:
            raise ValueError(f"未知角色：{role}；允许：{ROLES}")
        if environment_id not in (None, "auto") and environment_id not in self._store["environments"]:
            raise KeyError(f"未注册的环境：{environment_id}")
        self._store["selected"][f"{role}_environment_id"] = environment_id
        self._save()

    def selected_id(self, role: str) -> str | None:
        return self._store["selected"].get(f"{role}_environment_id")

    def get_selected(self, role: str) -> RuntimeEnvironment | None:
        """The chosen environment for a role, or None when unset/'auto'."""
        environment_id = self.selected_id(role)
        if environment_id in (None, "auto"):
            return None
        return self.get(environment_id)

    def _save(self) -> None:
        save_store(self._store, self._path)
