"""Bootstrap installer for GROMACS MD Studio.

This package deliberately uses only the Python standard library so the
installer can run before the private scientific Python environment exists.
"""

from .models import InstallPlan, SystemProfile

__all__ = ["InstallPlan", "SystemProfile"]
