"""Scientific artifact checks shared by heme route executors."""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from .errors import ValidationError


def write_validation_evidence(
    path: Path,
    *,
    route: str,
    checks: Sequence[Mapping[str, Any]],
    artifacts: Mapping[str, Any] | None = None,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [dict(row) for row in checks]
    payload = {
        "schema_version": 1,
        "route": str(route),
        "status": "PASS" if rows and all(row.get("status") == "PASS" for row in rows) else "FAIL",
        "checks": rows,
        "artifacts": dict(artifacts or {}),
    }
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8",
    )
    os.replace(temporary, path)
    return path


def validate_confirmed_center(center: Mapping[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    required = {
        "heme_type": "heme type",
        "oxidation_state": "Fe oxidation state",
        "spin_state": "spin state",
        "multiplicity": "spin multiplicity",
        "coordination_number": "coordination number",
        "confirmed_ph": "confirmed pH",
    }
    for key, label in required.items():
        value = center.get(key)
        passed = value not in {None, "", 0, "unconfirmed"}
        checks.append({
            "id": key, "status": "PASS" if passed else "FAIL",
            "detail": f"{label}: {value}",
        })
    for key, label in (
        ("state_confirmed", "chemical state confirmation"),
        ("axial_ligands_confirmed", "axial ligand confirmation"),
    ):
        checks.append({
            "id": key, "status": "PASS" if center.get(key) else "FAIL",
            "detail": label,
        })
    expected = max(0, int(center.get("coordination_number") or 4) - 4)
    actual = len([item for item in center.get("axial_ligands", []) if item])
    checks.append({
        "id": "axial_count", "status": "PASS" if expected == actual else "FAIL",
        "detail": f"expected {expected}; configured {actual}",
    })
    return checks


def validate_common_bundle(
    topology: Path, coordinates: Path, center: Mapping[str, Any],
) -> dict[str, Any]:
    topology = Path(topology)
    coordinates = Path(coordinates)
    checks = validate_confirmed_center(center)
    for key, path in (("topology", topology), ("coordinates", coordinates)):
        checks.append({
            "id": key,
            "status": "PASS" if path.is_file() and path.stat().st_size > 0 else "FAIL",
            "detail": str(path),
        })
    if topology.is_file():
        text = topology.read_text(encoding="utf-8", errors="replace")
        checks.append({
            "id": "molecules_section",
            "status": "PASS" if re.search(r"(?im)^\s*\[\s*molecules\s*\]", text) else "FAIL",
            "detail": "complete topology [ molecules ] section",
        })
        numbers = [
            float(value) for value in re.findall(
                r"(?<![A-Za-z])[-+]?(?:\d+\.\d*|\.\d+)(?:[Ee][-+]?\d+)?", text,
            )
        ]
        checks.append({
            "id": "finite_parameters",
            "status": "PASS" if all(math.isfinite(value) for value in numbers) else "FAIL",
            "detail": f"numeric values checked: {len(numbers)}",
        })
    if coordinates.is_file() and coordinates.suffix.lower() == ".gro":
        lines = coordinates.read_text(encoding="utf-8", errors="replace").splitlines()
        try:
            atom_count = int(lines[1].strip())
            gro_ok = atom_count > 0 and len(lines) >= atom_count + 3
        except (IndexError, ValueError):
            atom_count, gro_ok = 0, False
        checks.append({
            "id": "coordinate_count", "status": "PASS" if gro_ok else "FAIL",
            "detail": f"GRO atoms: {atom_count}",
        })
    status = "PASS" if checks and all(item["status"] == "PASS" for item in checks) else "FAIL"
    return {"status": status, "checks": checks}


def require_passing_checks(checks: Sequence[Mapping[str, Any]], label: str) -> None:
    failed = [str(item.get("detail") or item.get("id")) for item in checks if item.get("status") != "PASS"]
    if failed:
        raise ValidationError(f"{label} failed: " + "; ".join(failed))

