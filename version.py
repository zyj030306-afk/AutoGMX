"""Single source of truth for the AutoGMX version.

The app, workflow, reports, network User-Agents and build scripts consume this
value. Release tests keep it synchronized with ``pyproject.toml`` and packaging
metadata so extracted archives never advertise conflicting versions.
"""

from __future__ import annotations

__version__ = "0.6.71"
VERSION = __version__
