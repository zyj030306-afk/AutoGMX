"""Unified runtime-environment registry: discover, select, persist, reuse.

Lets AutoGMX register environments the user already has (a Windows GROMACS, a
WSL distro + any Conda env with the ligand tools, an SSH Linux VM), remember the
choice across restarts with a stable ``environment_id``, and reuse them instead
of re-installing. Registering an existing environment never modifies it, and
uninstalling AutoGMX never deletes an ``external`` environment.
"""

from .manager import EnvironmentManager
from .models import RuntimeEnvironment, make_environment_id
from .persistence import environments_path, load_store, save_store

__all__ = [
    "RuntimeEnvironment", "make_environment_id",
    "EnvironmentManager", "environments_path", "load_store", "save_store",
]
