"""Discover reviewed ligand parameter files near an input structure.

Given a ligand residue name, search the input file's folder and common parameter
sub-directories for a matching ``.itp`` (by ``[ moleculetype ]`` name or filename)
and its paired ``.gro`` / ``.prm``.  This only *locates* candidate files; the
existing import path still validates atom order, names, charge and family before
anything is trusted.  It never invents parameters.
"""

from __future__ import annotations

import re
from pathlib import Path

from .ligand import validate_ligand_files

_PARAM_SUBDIRS = (
    "", "params", "parameters", "param", "toppar", "topol", "topology",
    "ligand", "ligands", "itp", "ff", "gaff", "charmm",
)
_MAX_FOLDER_FILES = 2000
_MAX_FOLDER_DEPTH = 4


def moleculetype_name(itp_path: Path) -> str | None:
    """Return the first ``[ moleculetype ]`` name in an ITP, or None."""
    try:
        text = Path(itp_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    section: str | None = None
    for raw in text.splitlines():
        line = raw.split(";", 1)[0].strip()
        header = re.match(r"^\[\s*([^]]+)\s*\]", line)
        if header:
            section = header.group(1).strip().lower()
            continue
        if section == "moleculetype" and line and not line.startswith("#"):
            return line.split()[0]
    return None


def candidate_directories(input_path: Path) -> list[Path]:
    """Return existing directories to search, starting from the input's folder."""
    base = Path(input_path).resolve().parent
    directories: list[Path] = []
    for sub in _PARAM_SUBDIRS:
        directory = base / sub if sub else base
        if directory.is_dir() and directory not in directories:
            directories.append(directory)
    return directories


def discover_ligand_parameters(residue_name, input_path, *, aliases=()) -> dict | None:
    """Find an ITP matching the residue name; return paired files or None.

    Result: ``{itp, gro, prm, molecule_name, source_dir, matched_moleculetype}``.
    A candidate matching by ``[ moleculetype ]`` name and having a paired GRO is
    preferred over a filename-only match.
    """
    names = {str(residue_name).upper()} | {str(item).upper() for item in aliases}
    names = {name for name in names if name}
    if not names:
        return None
    best: tuple[tuple[bool, bool], dict] | None = None
    for directory in candidate_directories(input_path):
        for itp in sorted(directory.glob("*.itp")):
            molecule = moleculetype_name(itp)
            by_moleculetype = bool(molecule and molecule.upper() in names)
            by_filename = itp.stem.upper() in names
            if not (by_moleculetype or by_filename):
                continue
            gro = itp.with_suffix(".gro")
            prm = itp.with_suffix(".prm")
            candidate = {
                "itp": str(itp),
                "gro": str(gro) if gro.is_file() else None,
                "prm": str(prm) if prm.is_file() else None,
                "molecule_name": molecule,
                "source_dir": str(directory),
                "matched_moleculetype": by_moleculetype,
            }
            score = (by_moleculetype, gro.is_file())
            if best is None or score > best[0]:
                best = (score, candidate)
    return best[1] if best else None


def _bounded_parameter_files(folder: Path, suffix: str) -> list[Path]:
    """Recursively list a selected folder without wandering into an unbounded tree."""
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        return []
    found: list[Path] = []
    for path in sorted(root.rglob(f"*{suffix}"), key=lambda item: str(item).lower()):
        try:
            relative = path.resolve().relative_to(root)
        except (OSError, ValueError):
            continue
        if len(relative.parts) > _MAX_FOLDER_DEPTH or not path.is_file():
            continue
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        found.append(path.resolve())
        if len(found) >= _MAX_FOLDER_FILES:
            break
    return found


def discover_ligand_parameter_sets(
    folder: Path,
    residue_name: str = "",
    *,
    aliases=(),
) -> list[dict]:
    """Return every atom-order-compatible ITP/GRO set under a selected folder.

    Candidates are validated with the same parser used by the real import
    route.  Matching the current residue/molecule/filename affects ranking but
    is not required, because reviewed packages often use generic names such as
    ``MOL`` or ``LIG``.  Ambiguity is returned to the GUI instead of silently
    picking an arbitrary pair.
    """
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        return []
    names = {str(residue_name).upper(), *(str(item).upper() for item in aliases)} - {""}
    itp_files = _bounded_parameter_files(root, ".itp")
    gro_files = _bounded_parameter_files(root, ".gro")
    prm_files = _bounded_parameter_files(root, ".prm")
    prm_by_stem = {path.stem.lower(): path for path in prm_files}
    candidates: list[dict] = []
    seen: set[tuple[Path, Path]] = set()
    for itp in itp_files:
        molecule = moleculetype_name(itp)
        if not molecule:
            continue
        same_stem = [path for path in gro_files if path.stem.lower() == itp.stem.lower()]
        same_directory = [path for path in gro_files if path.parent == itp.parent and path not in same_stem]
        remaining = [path for path in gro_files if path not in same_stem and path not in same_directory]
        # Try the strongest pairing tier first.  Only fall back to the next
        # tier when no atom-compatible pair exists, keeping large folders fast.
        for tier in (same_stem, same_directory, remaining[:200]):
            added = 0
            for gro in tier:
                key = (itp, gro)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    validated = validate_ligand_files(itp, gro)
                except Exception:
                    # Incompatible pairs are ignored here and validated again
                    # after the user selects a surviving candidate.
                    continue
                residue = str(validated.residue_name).upper()
                molecule_upper = str(validated.molecule_name).upper()
                stem_upper = itp.stem.upper()
                name_matches = sorted(names & {residue, molecule_upper, stem_upper})
                prm = prm_by_stem.get(itp.stem.lower())
                if prm is None:
                    local_prms = [path for path in prm_files if path.parent == itp.parent]
                    prm = local_prms[0] if len(local_prms) == 1 else None
                score = (
                    1 if name_matches else 0,
                    1 if itp.stem.lower() == gro.stem.lower() else 0,
                    1 if itp.parent == gro.parent else 0,
                    1 if prm is not None else 0,
                    -len(itp.relative_to(root).parts),
                )
                candidates.append({
                    "itp": str(itp),
                    "gro": str(gro),
                    "prm": str(prm) if prm is not None else None,
                    "molecule_name": validated.molecule_name,
                    "residue_name": validated.residue_name,
                    "atom_count": validated.atom_count,
                    "net_charge": validated.net_charge,
                    "source_dir": str(itp.parent),
                    "name_matches": name_matches,
                    "same_stem": itp.stem.lower() == gro.stem.lower(),
                    "score": score,
                })
                added += 1
            if added:
                break
    candidates.sort(
        key=lambda item: (
            tuple(-int(value) for value in item["score"][:-1]),
            -int(item["score"][-1]),
            str(item["itp"]).lower(),
            str(item["gro"]).lower(),
        )
    )
    return candidates
