"""Dependency-light simulation-box geometry for GUI and VMD previews."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, Sequence

from .components import AMINO_ACIDS, NUCLEIC_ACIDS, AtomRecord, Component


Vector3 = tuple[float, float, float]
Matrix3 = tuple[Vector3, Vector3, Vector3]
PreviewSource = Literal["planned", "actual"]


@dataclass(frozen=True)
class ContainmentResult:
    atom_count: int
    outside_atom_count: int
    minimum_face_distance_nm: float

    @property
    def inside(self) -> bool:
        return self.atom_count > 0 and self.outside_atom_count == 0


@dataclass(frozen=True)
class BoxPreviewState:
    schema_version: int
    revision: int
    structure_revision: int
    source: PreviewSource
    box_type: str
    origin_nm: Vector3
    vectors_nm: Matrix3
    atom_count: int
    outside_atom_count: int
    minimum_face_distance_nm: float
    volume_nm3: float

    @property
    def inside(self) -> bool:
        return self.atom_count > 0 and self.outside_atom_count == 0

    def with_revisions(self, revision: int, structure_revision: int) -> "BoxPreviewState":
        return replace(
            self,
            revision=int(revision),
            structure_revision=int(structure_revision),
        )


def _dot(left: Vector3, right: Vector3) -> float:
    return sum(a * b for a, b in zip(left, right))


def _cross(left: Vector3, right: Vector3) -> Vector3:
    return (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )


def _norm(value: Vector3) -> float:
    return math.sqrt(_dot(value, value))


def _add(*values: Vector3) -> Vector3:
    return tuple(sum(value[index] for value in values) for index in range(3))  # type: ignore[return-value]


def _scale(value: Vector3, factor: float) -> Vector3:
    return tuple(component * factor for component in value)  # type: ignore[return-value]


def matrix_volume_nm3(vectors: Matrix3) -> float:
    """Return the absolute determinant of three periodic box vectors."""
    a, b, c = vectors
    return abs(_dot(a, _cross(b, c)))


def gromacs_box_vectors(
    box_type: str,
    extents_nm: Sequence[float],
    distance_nm: float,
) -> Matrix3:
    """Return GROMACS-compatible box vectors for an initial solute extent."""
    if len(extents_nm) != 3:
        raise ValueError("Box preview requires exactly three solute extents")
    if not math.isfinite(float(distance_nm)) or float(distance_nm) < 0:
        raise ValueError("Box distance must be finite and non-negative")
    extents = tuple(max(0.01, float(value)) for value in extents_nm)
    if not all(math.isfinite(value) for value in extents):
        raise ValueError("Solute extents must be finite")
    diameter = math.sqrt(sum(value * value for value in extents))
    image_distance = diameter + 2.0 * float(distance_nm)
    if box_type == "cubic":
        return (
            (image_distance, 0.0, 0.0),
            (0.0, image_distance, 0.0),
            (0.0, 0.0, image_distance),
        )
    if box_type == "dodecahedron":
        return (
            (image_distance, 0.0, 0.0),
            (0.0, image_distance, 0.0),
            (image_distance / 2.0, image_distance / 2.0, image_distance / math.sqrt(2.0)),
        )
    if box_type == "octahedron":
        return (
            (image_distance, 0.0, 0.0),
            (image_distance / 3.0, 2.0 * math.sqrt(2.0) * image_distance / 3.0, 0.0),
            (
                -image_distance / 3.0,
                math.sqrt(2.0) * image_distance / 3.0,
                math.sqrt(6.0) * image_distance / 3.0,
            ),
        )
    if box_type == "triclinic":
        lengths = tuple(value + 2.0 * float(distance_nm) for value in extents)
        return (
            (lengths[0], 0.0, 0.0),
            (0.0, lengths[1], 0.0),
            (0.0, 0.0, lengths[2]),
        )
    raise ValueError(f"Unsupported preview box type: {box_type}")


def evaluate_containment(
    coordinates_nm: Sequence[Vector3],
    *,
    origin_nm: Vector3,
    vectors_nm: Matrix3,
    tolerance: float = 1e-7,
) -> ContainmentResult:
    """Evaluate atom containment in a triclinic periodic unit cell."""
    a, b, c = vectors_nm
    determinant = _dot(a, _cross(b, c))
    volume = abs(determinant)
    if not math.isfinite(volume) or volume <= 1e-12:
        raise ValueError("Cannot evaluate a zero volume box")
    if not coordinates_nm:
        return ContainmentResult(0, 0, 0.0)
    reciprocal = (
        _scale(_cross(b, c), 1.0 / determinant),
        _scale(_cross(c, a), 1.0 / determinant),
        _scale(_cross(a, b), 1.0 / determinant),
    )
    heights = (
        volume / _norm(_cross(b, c)),
        volume / _norm(_cross(c, a)),
        volume / _norm(_cross(a, b)),
    )
    outside = 0
    minimum = math.inf
    for coordinate in coordinates_nm:
        relative = tuple(coordinate[index] - origin_nm[index] for index in range(3))
        fractions = tuple(_dot(relative, item) for item in reciprocal)
        if any(value < -tolerance or value > 1.0 + tolerance for value in fractions):
            outside += 1
        for fraction, height in zip(fractions, heights):
            minimum = min(minimum, fraction * height, (1.0 - fraction) * height)
    return ContainmentResult(len(coordinates_nm), outside, float(minimum))


def selected_atoms(
    atoms: Sequence[AtomRecord],
    components: Sequence[Component],
    selected_ids: Sequence[str],
) -> list[AtomRecord]:
    selected = {str(item) for item in selected_ids}
    source_indices = {
        index
        for component in components
        if component.id in selected
        for index in component.atom_indices
    }
    result = [atom for atom in atoms if atom.source_index in source_indices]
    return result or list(atoms)


def planned_box_preview(
    atoms: Sequence[AtomRecord],
    components: Sequence[Component],
    selected_ids: Sequence[str],
    *,
    box_type: str,
    distance_nm: float,
) -> BoxPreviewState:
    """Build a centered, auditable planning preview from imported coordinates."""
    chosen = selected_atoms(atoms, components, selected_ids)
    if not chosen:
        raise ValueError("A box preview requires at least one selected solute atom")
    coordinates = tuple((atom.x / 10.0, atom.y / 10.0, atom.z / 10.0) for atom in chosen)
    minima = tuple(min(row[axis] for row in coordinates) for axis in range(3))
    maxima = tuple(max(row[axis] for row in coordinates) for axis in range(3))
    extents = tuple(maxima[axis] - minima[axis] for axis in range(3))
    solute_center = tuple((minima[axis] + maxima[axis]) / 2.0 for axis in range(3))
    vectors = gromacs_box_vectors(box_type, extents, distance_nm)
    cell_center = _scale(_add(*vectors), 0.5)
    origin = tuple(solute_center[axis] - cell_center[axis] for axis in range(3))
    result = evaluate_containment(coordinates, origin_nm=origin, vectors_nm=vectors)
    return BoxPreviewState(
        schema_version=1,
        revision=0,
        structure_revision=0,
        source="planned",
        box_type=box_type,
        origin_nm=origin,  # type: ignore[arg-type]
        vectors_nm=vectors,
        atom_count=result.atom_count,
        outside_atom_count=result.outside_atom_count,
        minimum_face_distance_nm=result.minimum_face_distance_nm,
        volume_nm3=matrix_volume_nm3(vectors),
    )


def render_preview_pdb(
    atoms: Sequence[AtomRecord],
    components: Sequence[Component],
    selected_ids: Sequence[str],
) -> str:
    """Render selected imported coordinates as a deterministic VMD PDB."""
    chosen = selected_atoms(atoms, components, selected_ids)
    lines: list[str] = []
    for index, atom in enumerate(chosen, start=1):
        record = "ATOM" if str(atom.record).upper().startswith("ATOM") else "HETATM"
        name = str(atom.name or atom.element or "X")[:4]
        altloc = str(atom.altloc or " ")[:1]
        resname = str(atom.resname or "UNK").upper()[:3]
        chain = str(atom.chain or " ")[:1]
        resid = str(atom.resid or "1")[-4:]
        element = str(atom.element or name[:1] or "X").upper()[:2]
        lines.append(
            f"{record:<6}{index:>5} {name:^4}{altloc}{resname:>3} {chain}{resid:>4}    "
            f"{atom.x:>8.3f}{atom.y:>8.3f}{atom.z:>8.3f}  1.00  0.00          {element:>2}"
        )
    lines.append("END")
    return "\n".join(lines) + "\n"


def gro_box_vectors(values: Sequence[float]) -> Matrix3:
    """Convert a three- or nine-value GRO box record to three vectors."""
    box = [float(value) for value in values]
    if len(box) == 3:
        return ((box[0], 0.0, 0.0), (0.0, box[1], 0.0), (0.0, 0.0, box[2]))
    if len(box) == 9:
        xx, yy, zz, v1y, v1z, v2x, v2z, v3x, v3y = box
        return ((xx, v1y, v1z), (v2x, yy, v2z), (v3x, v3y, zz))
    raise ValueError("GRO box must contain either three or nine values")


def read_gro_preview(path: Path) -> tuple[tuple[Vector3, ...], Matrix3]:
    """Read centered atom coordinates and box vectors from a GRO preview."""
    source = Path(path).expanduser().resolve()
    lines = source.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) < 3:
        raise ValueError(f"GRO preview is incomplete: {source}")
    count = int(lines[1].strip())
    if len(lines) < count + 3:
        raise ValueError(f"GRO preview atom count exceeds available lines: {source}")
    coordinates: list[Vector3] = []
    for line in lines[2:2 + count]:
        padded = line.ljust(44)
        coordinates.append((
            float(padded[20:28]),
            float(padded[28:36]),
            float(padded[36:44]),
        ))
    vectors = gro_box_vectors([float(value) for value in lines[2 + count].split()])
    return tuple(coordinates), vectors


def _gro_preview_pdb(path: Path) -> str:
    source = Path(path).expanduser().resolve()
    lines = source.read_text(encoding="utf-8", errors="replace").splitlines()
    count = int(lines[1].strip())
    output: list[str] = []
    for serial, line in enumerate(lines[2:2 + count], start=1):
        padded = line.ljust(44)
        resid = int(padded[0:5])
        resname = padded[5:10].strip().upper()[:3] or "UNK"
        name = padded[10:15].strip()[:4] or "X"
        x = float(padded[20:28]) * 10.0
        y = float(padded[28:36]) * 10.0
        z = float(padded[36:44]) * 10.0
        record = "ATOM" if resname in AMINO_ACIDS or resname in NUCLEIC_ACIDS else "HETATM"
        element = "".join(character for character in name if character.isalpha())[:2].upper() or "X"
        output.append(
            f"{record:<6}{serial:>5} {name:^4} {resname:>3}  {resid:>4}    "
            f"{x:>8.3f}{y:>8.3f}{z:>8.3f}  1.00  0.00          {element:>2}"
        )
    output.append("END")
    return "\n".join(output) + "\n"


def measured_box_preview(
    report_path: Path,
    box_type: str,
) -> tuple[BoxPreviewState, str]:
    """Load the measured, unsolvated editconf preview selected by preflight."""
    report = Path(report_path).expanduser().resolve()
    try:
        payload = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read measured box report: {report}") from exc
    rows = payload.get("candidates") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError(f"Measured box report has no candidate list: {report}")
    matches = [
        item for item in rows
        if isinstance(item, dict) and str(item.get("type")) == str(box_type)
    ]
    if len(matches) != 1:
        raise ValueError(
            f"Measured box report must contain exactly one {box_type!r} candidate"
        )
    candidate = matches[0]
    if candidate.get("measurement_status") != "measured":
        raise ValueError(f"The {box_type} candidate has no measured editconf result")
    raw_path = str(candidate.get("preview_boxed_coordinates") or "").strip()
    if not raw_path:
        raise ValueError(f"The {box_type} candidate has no unsolvated boxed coordinates")
    project_root = report.parent.parent.resolve()
    allowed = (project_root / ".preflight" / "box_preview").resolve()
    if project_root not in allowed.parents:
        raise ValueError("Measured box preview directory escaped the project")
    boxed = Path(raw_path).expanduser()
    if not boxed.is_absolute():
        boxed = project_root / boxed
    boxed = boxed.resolve()
    if boxed != allowed and allowed not in boxed.parents:
        raise ValueError(f"Measured box coordinate path is outside preflight preview: {boxed}")
    if not boxed.is_file():
        raise ValueError(f"Measured boxed coordinates do not exist: {boxed}")
    coordinates, vectors = read_gro_preview(boxed)
    origin = (0.0, 0.0, 0.0)
    result = evaluate_containment(
        coordinates,
        origin_nm=origin,
        vectors_nm=vectors,
    )
    state = BoxPreviewState(
        schema_version=1,
        revision=0,
        structure_revision=0,
        source="actual",
        box_type=str(box_type),
        origin_nm=origin,
        vectors_nm=vectors,
        atom_count=result.atom_count,
        outside_atom_count=result.outside_atom_count,
        minimum_face_distance_nm=result.minimum_face_distance_nm,
        volume_nm3=matrix_volume_nm3(vectors),
    )
    return state, _gro_preview_pdb(boxed)
