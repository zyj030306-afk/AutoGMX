"""Helpers for the optional real-GROMACS safe-stop integration test."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


def resolve_gromacs(configured: str | os.PathLike[str] | None = None) -> str | None:
    """Resolve the configured executable without inventing a bundled binary."""
    candidate = configured or os.environ.get("AUTOGMX_GMX")
    if candidate:
        resolved = shutil.which(str(candidate)) or str(candidate)
        if Path(resolved).is_file() or shutil.which(str(candidate)):
            return resolved
        return None
    return shutil.which("gmx") or shutil.which("gmx.exe")


def write_neutral_system(root: Path) -> tuple[Path, Path, Path]:
    """Write a self-contained 512-particle neutral cubic LJ system.

    The fixture deliberately uses one neutral atom per molecule and an inline
    topology, so the optional integration test has no force-field/download
    dependency.  Coordinates occupy an 8x8x8 lattice in a 4 nm cubic box.
    """
    root.mkdir(parents=True, exist_ok=True)
    gro = root / "start.gro"
    top = root / "topol.top"
    mdp = root / "md.mdp"
    atoms = []
    index = 1
    for ix in range(8):
        for iy in range(8):
            for iz in range(8):
                atoms.append(
                    f"    1C    C  {index:4d}   {0.25 + 0.5*ix:7.3f}   "
                    f"{0.25 + 0.5*iy:7.3f}   {0.25 + 0.5*iz:7.3f}"
                )
                index += 1
    gro.write_text(
        "Neutral 512-particle cubic LJ system\n"
        "512\n" + "\n".join(atoms) + "\n   4.0   4.0   4.0\n",
        encoding="utf-8",
    )
    top.write_text(
        "[ defaults ]\n"
        "1 1 no 1.0 1.0\n\n"
        "[ atomtypes ]\n"
        "C  6  12.011  0.0  A  0.34  0.276144\n\n"
        "[ moleculetype ]\n"
        "neutral  3\n\n"
        "[ atoms ]\n"
        "1  C  1  neutral  C  1  0.0  12.011\n\n"
        "[ system ]\n"
        "neutral 512-particle cubic system\n\n"
        "[ molecules ]\n"
        "neutral  512\n",
        encoding="utf-8",
    )
    mdp.write_text(
        "integrator = md\n"
        "dt = 0.001\n"
        "nsteps = 200000\n"
        "nstlist = 10\n"
        "cutoff-scheme = Verlet\n"
        "coulombtype = Cut-off\n"
        "rcoulomb = 0.9\n"
        "vdwtype = Cut-off\n"
        "rvdw = 0.9\n"
        "rlist = 0.9\n"
        "pbc = xyz\n"
        "nstxout = 10\n"
        "nstvout = 10\n"
        "nstenergy = 10\n"
        "nstlog = 10\n"
        "nstcheckpoint = 10\n"
        "continuation = yes\n",
        encoding="utf-8",
    )
    return gro, top, mdp


def run_gromacs(executable: str, args: list[str], *, cwd: Path, timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
        [executable, *args], cwd=str(cwd), text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or ""
        if isinstance(output, bytes):
            output = output.decode(errors="replace")
        return subprocess.CompletedProcess([executable, *args], 124, output, "timeout")
