"""Auditable simulation-box comparison and recommendation."""

from __future__ import annotations

import json
import hashlib
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from .box_preview import gromacs_box_vectors, matrix_volume_nm3, selected_atoms
from .components import AtomRecord, Component


def _selected_atoms(
    atoms: Sequence[AtomRecord],
    components: Sequence[Component],
    selected_ids: Sequence[str],
) -> list[AtomRecord]:
    return selected_atoms(atoms, components, selected_ids)


def compare_box_candidates(
    atoms: Sequence[AtomRecord],
    components: Sequence[Component],
    selected_ids: Sequence[str],
    *,
    distance_nm: float,
    system_type: str = "protein-ligand",
) -> dict[str, Any]:
    """Compare supported editconf box shapes using transparent estimates.

    Coordinate extents are exact for the selected starting pose.  Volumes and
    water counts are planning estimates; the final values are recalculated from
    the generated GRO file after ``gmx editconf``/``gmx solvate``.
    """
    chosen = _selected_atoms(atoms, components, selected_ids)
    coordinates_nm = [
        (atom.x / 10.0, atom.y / 10.0, atom.z / 10.0) for atom in chosen
    ]
    extents = [
        max(row[axis] for row in coordinates_nm) - min(row[axis] for row in coordinates_nm)
        for axis in range(3)
    ]
    safe_extents = [max(0.01, value) for value in extents]
    diameter_upper = math.sqrt(sum(value * value for value in safe_extents))
    box_types = ("dodecahedron", "cubic", "octahedron", "triclinic")
    matrices = {
        box_type: gromacs_box_vectors(
            box_type, safe_extents, float(distance_nm),
        )
        for box_type in box_types
    }
    volumes = {
        box_type: matrix_volume_nm3(vectors)
        for box_type, vectors in matrices.items()
    }
    minimum_volume = min(volumes.values())
    solute_volume_estimate = len(chosen) * 0.012
    candidates: list[dict[str, Any]] = []
    for box_type in box_types:
        vectors = matrices[box_type]
        volume = volumes[box_type]
        solvent_volume = max(0.0, volume - solute_volume_estimate)
        water_count = max(0, round(solvent_volume * 33.3))
        candidates.append({
            "type": box_type,
            "estimated_volume_nm3": round(volume, 3),
            "estimated_water_molecules": int(water_count),
            "estimated_total_atoms": int(len(chosen) + water_count * 3),
            "minimum_solute_to_face_distance_nm": float(distance_nm),
            "relative_cost": round(volume / minimum_volume, 3),
            "box_vectors_estimate_nm": [
                round(math.sqrt(sum(component * component for component in row)), 3)
                for row in vectors
            ],
            "box_matrix_estimate_nm": [
                [round(component, 6) for component in row]
                for row in vectors
            ],
        })

    aspect_ratio = max(safe_extents) / max(0.01, min(safe_extents))
    system_key = str(system_type).lower()
    warnings: list[str] = []
    if "membrane" in system_key:
        recommended = "triclinic"
        reason = "膜/各向异性体系优先保持与膜平面匹配的三斜/长方体盒；仍需人工确认 XY 与 Z 水层。"
        warnings.append("自动几何估计不能替代膜法向、面积/脂质和半各向同性压力耦合检查。")
    elif "nucleic" in system_key or aspect_ratio >= 2.0:
        recommended = "triclinic"
        reason = "所选溶质较细长或各向异性；三斜盒可减少沿短轴的无效水，但必须给旋转和构象变化留余量。"
        warnings.append("细长溶质可能在模拟中旋转；不要只按初始主轴建立过紧的长方体盒。")
    else:
        recommended = "dodecahedron"
        reason = "所选溶质近似紧凑；菱形十二面体通常比相同周期镜像距离的立方盒减少约 29% 体积。"

    return {
        "schema_version": 1,
        "selected_atom_count": len(chosen),
        "solute_extents_nm": [round(item, 3) for item in safe_extents],
        "extent_aspect_ratio": round(aspect_ratio, 3),
        "diameter_upper_bound_nm": round(diameter_upper, 3),
        "distance_nm": float(distance_nm),
        "system_type": system_type,
        "recommended_type": recommended,
        "recommendation_reason": reason,
        "candidates": candidates,
        "warnings": warnings,
        "limitations": [
            "体积、水数和总原子数是建模前估计；最终值必须从生成的 GRO 与拓扑复算。",
            "当前坐标不能预测展开、解离、结构域运动或膜形变；预期大尺度运动时应增大边界距离。",
            "GROMACS editconf -d 的可直接盒型为 triclinic、cubic、dodecahedron 和 octahedron。",
        ],
    }


def measure_box_candidates(
    selected_pdb: Path,
    comparison: Mapping[str, Any],
    *,
    runner: Any,
    gmx: str,
    water_box: str,
    work_root: Path,
) -> dict[str, Any]:
    """Run short editconf/solvate previews and attach measured box costs."""
    source = Path(selected_pdb)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
    distance = float(comparison.get("distance_nm", 1.2))
    work = Path(work_root) / f"{digest}_{distance:g}nm"
    work.mkdir(parents=True, exist_ok=True)
    result = dict(comparison)
    candidates: list[dict[str, Any]] = []
    for raw in comparison.get("candidates", []):
        candidate = dict(raw)
        box_type = str(candidate["type"])
        boxed = work / f"{box_type}_boxed.gro"
        solvated = work / f"{box_type}_solvated.gro"
        try:
            if not boxed.is_file():
                runner.run(
                    [
                        gmx, "editconf", "-f", str(source), "-o", str(boxed),
                        "-bt", box_type, "-d", f"{distance:g}", "-c",
                    ],
                    cwd=work, required_inputs=[source], expected_outputs=[boxed],
                )
            if not solvated.is_file():
                runner.run(
                    [
                        gmx, "solvate", "-cp", str(boxed), "-cs", water_box,
                        "-o", str(solvated),
                    ],
                    cwd=work, required_inputs=[boxed], expected_outputs=[solvated],
                )
            from .system_builder import box_volume_nm3, gro_residue_counts, parse_gro

            atoms, vectors = parse_gro(solvated)
            counts = gro_residue_counts(solvated)
            water_count = sum(
                counts.get(name, 0)
                for name in {"HOH", "WAT", "SOL", "TIP3", "TIP3P", "SPC", "SPCE"}
            )
            candidate.update({
                "measurement_status": "measured",
                "measured_box_values_nm": vectors,
                "measured_volume_nm3": box_volume_nm3(vectors),
                "measured_water_molecules": water_count,
                "measured_total_atoms": len(atoms),
                "preview_boxed_coordinates": str(boxed.resolve()),
                "preview_coordinates": str(solvated.resolve()),
            })
        except Exception as exc:
            candidate.update({
                "measurement_status": "estimate-only",
                "measurement_error": f"{type(exc).__name__}: {exc}",
            })
        candidates.append(candidate)
    result["candidates"] = candidates
    result["measurement_method"] = (
        "gmx editconf followed by gmx solvate without topology mutation; "
        "final production build is still rechecked"
    )
    return result


def write_box_comparison(data: Mapping[str, Any], report_dir: Path) -> tuple[Path, Path]:
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    json_path = report_dir / "box_comparison.json"
    md_path = report_dir / "box_comparison.md"
    json_path.write_text(json.dumps(dict(data), indent=2, ensure_ascii=False), encoding="utf-8")
    lines = [
        "# 模拟盒比较",
        "",
        f"- 所选原子数：{data['selected_atom_count']}",
        f"- 溶质 XYZ 尺寸：{data['solute_extents_nm']} nm",
        f"- 盒边界距离：{data['distance_nm']} nm",
        f"- 推荐盒型：**{data['recommended_type']}**",
        f"- 推荐理由：{data['recommendation_reason']}",
        "",
        "| 盒型 | 估算体积 (nm³) | 实测体积 (nm³) | 估算/实测水数 | 实测总原子数 | 相对成本 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in data.get("candidates", []):
        lines.append(
            f"| {item['type']} | {item['estimated_volume_nm3']} | "
            f"{item.get('measured_volume_nm3', 'n/a')} | "
            f"{item['estimated_water_molecules']} / {item.get('measured_water_molecules', 'n/a')} | "
            f"{item.get('measured_total_atoms', 'n/a')} | {item['relative_cost']} |"
        )
    lines.extend(["", "## 警告与边界", ""])
    lines.extend(f"- {item}" for item in data.get("warnings", []))
    lines.extend(f"- {item}" for item in data.get("limitations", []))
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path
