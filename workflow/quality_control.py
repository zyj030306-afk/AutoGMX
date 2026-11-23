"""Post-command log and output quality checks."""

from __future__ import annotations

import json
import csv
import html
import io
import re
import statistics
from pathlib import Path
from typing import Any, Iterable, Mapping

from .config import AUTOMATIC_SALTS, salt_definition
from .state_machine.store import _write_text_atomic


PATTERNS = {
    "FATAL": [r"Fatal error", r"Particle coordinate is nan", r"Segmentation fault"],
    "ERROR": [r"constraint failure", r"blowing up"],
    "WARNING": [r"LINCS WARNING", r"There were \d+ inconsistent shifts", r"step \d+: Water molecule"],
}


def scan_text(text: str, source: str) -> list[dict[str, str]]:
    """Scan GROMACS output for well-known instability signatures."""
    findings: list[dict[str, str]] = []
    for level, patterns in PATTERNS.items():
        for pattern in patterns:
            matches = re.findall(pattern, text, re.I)
            if matches:
                findings.append({"level": level, "source": source, "message": f"{pattern}: {len(matches)} occurrence(s)"})
    return findings


def inspect_stage(
    stage_dir: Path,
    stem: str,
    expected: Iterable[str],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect one simulation stage without inventing physical convergence."""
    stage_dir = Path(stage_dir)
    findings: list[dict[str, str]] = []
    outputs: dict[str, dict[str, Any]] = {}
    for suffix in expected:
        path = stage_dir / f"{stem}.{suffix}"
        exists = path.is_file()
        size = path.stat().st_size if exists else 0
        outputs[suffix] = {"path": str(path), "exists": exists, "size_bytes": size}
        if not exists or size == 0:
            findings.append({"level": "ERROR", "source": str(path), "message": "Expected output missing or empty"})
    for suffix in ("log", "out", "err"):
        path = stage_dir / f"{stem}.{suffix}"
        if path.is_file():
            findings.extend(scan_text(path.read_text(encoding="utf-8", errors="replace"), str(path)))
    log_path = stage_dir / f"{stem}.log"
    if stem == "em" and log_path.is_file():
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        force_matches = re.findall(
            r"Maximum\s+force\s*=\s*([-+0-9.eE]+)", log_text, flags=re.I,
        )
        if force_matches:
            maximum_force = float(force_matches[-1])
            tolerance = float(
                (config or {}).get("simulation", {}).get(
                    "em_force_tolerance_kj_mol_nm", 1000.0,
                )
            )
            level = "INFO" if maximum_force <= tolerance else "ERROR"
            findings.append({
                "level": level,
                "source": str(log_path),
                "message": (
                    f"Maximum force {maximum_force:.6g} kJ mol^-1 nm^-1; "
                    f"required <= {tolerance:.6g}"
                ),
            })
        if re.search(r"did not converge|reached the maximum number of steps", log_text, re.I):
            findings.append({
                "level": "ERROR",
                "source": str(log_path),
                "message": "Energy minimization did not reach the configured convergence criterion",
            })
    status = "PASS"
    if any(item["level"] in {"ERROR", "FATAL"} for item in findings):
        status = "FAIL"
    elif findings:
        status = "WARNING"
    return {"stage": stem, "status": status, "outputs": outputs, "findings": findings}


def scan_command_log(path: Path) -> list[dict[str, str]]:
    """Scan JSONL command stdout/stderr records."""
    findings: list[dict[str, str]] = []
    if not path.is_file():
        return findings
    for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            findings.append({"level": "WARNING", "source": f"{path}:{number}", "message": "Malformed command log record"})
            continue
        combined = f"{record.get('stdout', '')}\n{record.get('stderr', '')}"
        findings.extend(scan_text(combined, f"command record {number}"))
        if int(record.get("returncode", 0)) != 0:
            findings.append({"level": "ERROR", "source": f"command record {number}", "message": f"Nonzero exit code {record['returncode']}"})
    return findings


def write_quality_report(project_root: Path, stage_results: list[dict[str, Any]]) -> Path:
    """Write a level-graded Markdown QC report."""
    global_findings = scan_command_log(project_root / "logs" / "commands.log")
    lines = ["# Quality control", "", "## Stage outputs", ""]
    for stage in stage_results:
        lines.append(f"- **{stage['stage']}**: {stage['status']}")
        lines.extend(
            f"  - {item['level']}: {item['message']} ({item['source']})"
            for item in stage.get("findings", [])
        )
    lines.extend(["", "## Global log findings", ""])
    if global_findings:
        lines.extend(f"- **{item['level']}** — {item['message']} ({item['source']})" for item in global_findings)
    else:
        lines.append("- INFO — No recognized fatal/LINCS/NaN signature in recorded command output.")
    lines.extend([
        "", "## Interpretation limits", "",
        "- Absence of log warnings does not prove equilibration or adequate sampling.",
        "- Temperature, pressure and density statistics are evaluated after energy extraction during analysis.",
        "- Ligand retention and trajectory frame counts are evaluated only after trajectory analysis.",
    ])
    output = project_root / "reports" / "quality_control.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output


def _xvg_columns(path: Path) -> tuple[list[str], list[list[float]]]:
    legends: dict[int, str] = {}
    rows: list[list[float]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = re.search(r's(\d+)\s+legend\s+"([^"]+)"', line)
        if match:
            legends[int(match.group(1))] = match.group(2)
        if not line.strip() or line.lstrip().startswith(("#", "@", "&")):
            continue
        try:
            rows.append([float(item) for item in line.split()])
        except ValueError:
            continue
    width = max((len(row) for row in rows), default=0)
    names = ["Time"] + [legends.get(i, f"Series {i + 1}") for i in range(max(0, width - 1))]
    return names, [[row[i] for row in rows if i < len(row)] for i in range(width)]


def append_analysis_quality(
    project_root: Path, config: Mapping[str, Any], *, analysis_root: Path | None = None,
) -> list[dict[str, str]]:
    """Append quantitative temperature/density/distance/frame checks after analysis."""
    findings: list[dict[str, str]] = []
    analysis_dir = Path(analysis_root) if analysis_root is not None else project_root / "analysis"
    thermodynamics = analysis_dir / "thermodynamics.xvg"
    if thermodynamics.is_file():
        names, columns = _xvg_columns(thermodynamics)
        values = {name.lower(): column for name, column in zip(names[1:], columns[1:])}
        temperature = next((v for k, v in values.items() if "temperature" in k), None)
        density = next((v for k, v in values.items() if "density" in k), None)
        pressure = next((v for k, v in values.items() if "pressure" in k), None)
        target_t = float(config.get("simulation", {}).get("temperature_K", 310))
        target_p = float(config.get("simulation", {}).get("pressure_bar", 1))
        if temperature:
            mean = statistics.fmean(temperature)
            level = "INFO" if abs(mean - target_t) <= 5 else "WARNING"
            findings.append({"level": level, "source": str(thermodynamics), "message": f"Mean temperature {mean:.2f} K (target {target_t:.2f} K)"})
        if density:
            mean = statistics.fmean(density)
            level = "INFO" if 800 <= mean <= 1200 else "WARNING"
            findings.append({"level": level, "source": str(thermodynamics), "message": f"Mean density {mean:.2f} kg m^-3"})
        if pressure:
            mean = statistics.fmean(pressure)
            level = "INFO" if abs(mean - target_p) <= 100 else "WARNING"
            findings.append({"level": level, "source": str(thermodynamics), "message": f"Mean pressure {mean:.2f} bar (instantaneous fluctuations can be large)"})
    distance = analysis_dir / "distance" / "protein_ligand_com.xvg"
    if distance.is_file():
        _names, columns = _xvg_columns(distance)
        if len(columns) > 1 and columns[1]:
            final_distance = columns[1][-1]
            level = "WARNING" if final_distance > 2.0 else "INFO"
            findings.append({"level": level, "source": str(distance), "message": f"Final receptor–ligand COM distance {final_distance:.3f} nm; this alone does not define binding"})
    rmsd = analysis_dir / "rmsd" / "receptor_backbone.xvg"
    if rmsd.is_file():
        _names, columns = _xvg_columns(rmsd)
        observed = len(columns[0]) if columns else 0
        sim = config.get("simulation", {})
        from .config import time_to_ps
        production_ps = time_to_ps(sim.get("production_time_ns", 100), default_unit="ns")
        start_ps = float(config.get("analysis", {}).get("start_time_ns", 0) or 0) * 1000
        end_value = config.get("analysis", {}).get("end_time_ns")
        end_ps = min(production_ps, float(end_value) * 1000) if end_value is not None else production_ps
        sampled_ps = max(0.0, end_ps - start_ps)
        expected = int(round(sampled_ps / float(sim.get("trajectory_interval_ps", 10)))) + 1
        level = "INFO" if abs(observed - expected) <= 2 else "WARNING"
        findings.append({"level": level, "source": str(rmsd), "message": f"Analyzed frames {observed}; expected approximately {expected}"})
    output = project_root / "reports" / "quality_control.md"
    with output.open("a", encoding="utf-8") as handle:
        handle.write("\n## Post-analysis quantitative checks\n\n")
        if findings:
            for item in findings:
                handle.write(f"- **{item['level']}** — {item['message']} ({item['source']})\n")
        else:
            handle.write("- WARNING — Quantitative analysis outputs were unavailable.\n")
    return findings


def append_equilibration_quality(project_root: Path, config: Mapping[str, Any]) -> list[dict[str, str]]:
    """Evaluate EM/NVT/NPT energy summaries and append them to the QC report."""
    findings: list[dict[str, str]] = []
    target_t = float(config.get("simulation", {}).get("temperature_K", 310))
    target_p = float(config.get("simulation", {}).get("pressure_bar", 1))
    replicas = int(config.get("simulation", {}).get("replicas", 1))
    stage_files: list[tuple[str, Path]] = [("em", project_root / "06_em" / "em_summary.xvg")]
    for replica in range(1, replicas + 1):
        suffix = Path(f"replica_{replica:03d}") if replicas > 1 else Path()
        stage_files.extend([
            (f"nvt replica {replica}", project_root / "07_nvt" / suffix / "nvt_summary.xvg"),
            (f"npt replica {replica}", project_root / "08_npt" / suffix / "npt_summary.xvg"),
        ])
    for stage, path in stage_files:
        if not path.is_file():
            continue
        names, columns = _xvg_columns(path)
        values = {name.lower(): column for name, column in zip(names[1:], columns[1:])}
        temperature = next((v for k, v in values.items() if "temperature" in k), None)
        pressure = next((v for k, v in values.items() if "pressure" in k), None)
        density = next((v for k, v in values.items() if "density" in k), None)
        potential = next((v for k, v in values.items() if "potential" in k), None)
        if temperature:
            mean = statistics.fmean(temperature)
            level = "INFO" if abs(mean - target_t) <= 5 else "WARNING"
            findings.append({"level": level, "source": str(path), "message": f"{stage}: mean temperature {mean:.2f} K (target {target_t:.2f} K)"})
        if pressure:
            mean = statistics.fmean(pressure)
            level = "INFO" if abs(mean - target_p) <= 100 else "WARNING"
            findings.append({"level": level, "source": str(path), "message": f"{stage}: mean pressure {mean:.2f} bar"})
        if density:
            mean = statistics.fmean(density)
            level = "INFO" if 800 <= mean <= 1200 else "WARNING"
            findings.append({"level": level, "source": str(path), "message": f"{stage}: mean density {mean:.2f} kg m^-3"})
        if potential and stage == "em":
            findings.append({"level": "INFO", "source": str(path), "message": f"EM final potential energy {potential[-1]:.6g} kJ mol^-1"})
    output = project_root / "reports" / "quality_control.md"
    with output.open("a", encoding="utf-8") as handle:
        handle.write("\n## Equilibration statistics\n\n")
        if findings:
            for item in findings:
                handle.write(f"- **{item['level']}** — {item['message']} ({item['source']})\n")
        else:
            handle.write("- WARNING — EM/NVT/NPT energy summaries were unavailable.\n")
    return findings


def _effective_sample_size(values: list[float], max_lag: int = 200) -> float:
    """Estimate ESS with a positive-sequence autocorrelation truncation."""
    n = len(values)
    if n < 3:
        return float(n)
    mean = statistics.fmean(values)
    centered = [value - mean for value in values]
    variance = sum(value * value for value in centered) / n
    if variance <= 0:
        return float(n)
    correlation_sum = 0.0
    for lag in range(1, min(max_lag, n // 4) + 1):
        covariance = sum(
            centered[index] * centered[index + lag]
            for index in range(n - lag)
        ) / (n - lag)
        rho = covariance / variance
        if rho <= 0:
            break
        correlation_sum += rho
    return max(1.0, min(float(n), n / (1.0 + 2.0 * correlation_sum)))


def _window_stability(name: str, values: list[float]) -> dict[str, Any]:
    midpoint = len(values) // 2
    first = values[:midpoint]
    second = values[midpoint:]
    mean_first = statistics.fmean(first)
    mean_second = statistics.fmean(second)
    difference = abs(mean_second - mean_first)
    key = name.lower()
    if "temperature" in key:
        threshold, unit = 5.0, "K"
    elif "density" in key:
        threshold, unit = 30.0, "kg m^-3"
    elif "volume" in key:
        threshold = max(1e-12, abs(mean_second) * 0.03)
        unit = "nm^3 (3% window-mean tolerance)"
    elif "potential" in key:
        threshold = max(1e-12, abs(mean_second) * 0.02)
        unit = "kJ mol^-1 (2% window-mean tolerance)"
    else:
        # Instantaneous pressure is deliberately not a hard equilibrium gate.
        threshold, unit = float("inf"), "informational"
    return {
        "observable": name,
        "mean_previous_window": mean_first,
        "mean_final_window": mean_second,
        "absolute_change": difference,
        "threshold": threshold,
        "threshold_unit": unit,
        "stable": difference <= threshold,
        "effective_sample_size": _effective_sample_size(values),
        "sample_count": len(values),
    }


def write_equilibration_diagnostics(
    project_root: Path,
    config: Mapping[str, Any],
) -> dict[str, Any]:
    """Propose stable NPT windows without claiming whole-system equilibration."""
    root = Path(project_root)
    reports = root / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    replicas = int(config.get("simulation", {}).get("replicas", 1))
    records: list[dict[str, Any]] = []
    for replica in range(1, replicas + 1):
        suffix = Path(f"replica_{replica:03d}") if replicas > 1 else Path()
        path = root / "08_npt" / suffix / "npt_summary.xvg"
        item: dict[str, Any] = {
            "replica": replica,
            "source": str(path),
            "assessable": False,
            "stable_candidate": False,
            "candidate_start_ps": None,
            "observables": [],
            "reason": "NPT summary is missing or has too few samples",
        }
        if path.is_file():
            names, columns = _xvg_columns(path)
            time_values = columns[0] if columns else []
            selected: list[tuple[str, list[float]]] = []
            for name, values in zip(names[1:], columns[1:]):
                if any(token in name.lower() for token in ("temperature", "density", "volume", "pressure")):
                    selected.append((name, values))
            if len(time_values) >= 10 and selected:
                start = len(time_values) // 2
                diagnostics = [
                    _window_stability(name, values[start:])
                    for name, values in selected
                    if len(values[start:]) >= 4
                ]
                gated = [
                    row for row in diagnostics
                    if any(token in row["observable"].lower() for token in ("temperature", "density", "volume"))
                ]
                assessable = bool(gated)
                stable = assessable and all(row["stable"] for row in gated)
                item.update({
                    "assessable": assessable,
                    "stable_candidate": stable,
                    "candidate_start_ps": time_values[start] if stable else None,
                    "observables": diagnostics,
                    "reason": (
                        "后半段相邻窗口均值在预设阈值内；这是候选分析起点，不是整个体系完全平衡的证明。"
                        if stable else
                        "至少一个温度/密度/体积窗口仍显示明显均值变化；建议延长平衡并人工检查。"
                    ),
                })
        records.append(item)

    assessable = bool(records) and all(item["assessable"] for item in records)
    stable = assessable and all(item["stable_candidate"] for item in records)
    result = {
        "schema_version": 1,
        "assessable": assessable,
        "stable_candidate": stable,
        "replicas": records,
        "interpretation": (
            "每个重复均按 NPT 后半段的两个相邻窗口比较温度、密度和体积。"
            "结果只提出可供用户审查的平衡后候选区间，不以固定 NVT/NPT 时长或单一 RMSD 宣告完全平衡。"
        ),
    }
    salt = salt_definition(config)
    salt_pair = AUTOMATIC_SALTS.get(str(salt.get("component") or ""))
    effective_salt: dict[str, Any] = {
        "schema_version": 1,
        "requested": salt,
        "bulk_salt_enabled": bool(salt.get("enabled", bool(salt.get("amount_mM", 0)))),
        "replicas": [],
        "note": (
            "Effective concentration uses the final explicit ion-pair count and the NPT final-window "
            "mean volume. Neutralizing excess ions are reported separately from paired salt."
        ),
    }
    ionized = root / "05_ions" / "ionized.gro"
    if salt_pair and ionized.is_file():
        from .system_builder import gro_residue_counts
        from .phosphate_buffer import phosphate_buffer_definition
        from .explicit_buffer import explicit_buffer_definition

        ion_counts = gro_residue_counts(ionized)
        cation = str(salt_pair["cation"])
        anion = str(salt_pair["anion"])
        observed_cations = int(ion_counts.get(cation, 0))
        anions = int(ion_counts.get(anion, 0))
        reserved_buffer_cations = 0
        reserved_buffer_anions = 0
        if cation == "K" and phosphate_buffer_definition(config)["enabled"]:
            metadata_path = root / "02_topology" / "topology_components.json"
            try:
                topology_metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                forms = {
                    str(item.get("formula")): item
                    for item in topology_metadata.get("buffer_topologies", [])
                    if isinstance(item, Mapping)
                }
                reserved_buffer_cations = (
                    int(ion_counts.get(str(forms["KH2PO4"]["residue_name"]).upper(), 0))
                    + 2 * int(ion_counts.get(str(forms["K2HPO4"]["residue_name"]).upper(), 0))
                )
            except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
                reserved_buffer_cations = 0
        generic_buffer = explicit_buffer_definition(config)
        if generic_buffer["enabled"]:
            metadata_path = root / "02_topology" / "topology_components.json"
            try:
                topology_metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                forms = [
                    item for item in topology_metadata.get("buffer_topologies", [])
                    if isinstance(item, Mapping) and item.get("kind") == "explicit-buffer-form"
                ]
                buffer_charge = sum(
                    int(ion_counts.get(str(item["residue_name"]).upper(), 0))
                    * int(round(float(item.get("net_charge", 0))))
                    for item in forms
                )
                if buffer_charge < 0 and cation == generic_buffer["counter_cation"]:
                    reserved_buffer_cations += abs(buffer_charge)
                elif buffer_charge > 0 and anion == generic_buffer["counter_anion"]:
                    reserved_buffer_anions += abs(buffer_charge)
            except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
                pass
        cations = max(0, observed_cations - reserved_buffer_cations)
        anions = max(0, anions - reserved_buffer_anions)
        pairs = min(cations, anions)
        effective_salt.update({
            "cation": cation,
            "anion": anion,
            "cation_count": cations,
            "observed_cation_count": observed_cations,
            "reserved_buffer_cations": reserved_buffer_cations,
            "reserved_buffer_anions": reserved_buffer_anions,
            "anion_count": anions,
            "paired_salt_count": pairs,
            "neutralizing_excess_cations": max(0, cations - pairs),
            "neutralizing_excess_anions": max(0, anions - pairs),
        })
        for item in records:
            volume_row = next(
                (
                    row for row in item.get("observables", [])
                    if "volume" in str(row.get("observable", "")).lower()
                ),
                None,
            )
            volume_nm3 = (
                float(volume_row["mean_final_window"])
                if volume_row and float(volume_row.get("mean_final_window", 0)) > 0
                else None
            )
            effective_mM = (
                pairs / (0.602214076 * volume_nm3) * 1000.0
                if volume_nm3 else None
            )
            effective_salt["replicas"].append({
                "replica": item["replica"],
                "npt_final_window_mean_volume_nm3": volume_nm3,
                "effective_paired_salt_mM": effective_mM,
            })
    salt_json = reports / "effective_salt_concentration.json"
    _write_text_atomic(salt_json, json.dumps(effective_salt, indent=2, ensure_ascii=False))
    salt_lines = [
        "# Effective salt concentration", "",
        f"- Requested: {salt if effective_salt['bulk_salt_enabled'] else '无体相盐（0 mM）'}",
        f"- Cation/anion counts: {effective_salt.get('cation_count', 'n/a')} / "
        f"{effective_salt.get('anion_count', 'n/a')}",
        f"- Paired salt molecules: {effective_salt.get('paired_salt_count', 'n/a')}", "",
        "| Replica | NPT mean volume (nm³) | Effective paired salt (mM) |",
        "| ---: | ---: | ---: |",
    ]
    salt_lines.extend(
        f"| {item['replica']} | {item['npt_final_window_mean_volume_nm3'] or 'n/a'} | "
        f"{item['effective_paired_salt_mM'] or 'n/a'} |"
        for item in effective_salt.get("replicas", [])
    )
    salt_lines.extend(["", effective_salt["note"]])
    _write_text_atomic(reports / "effective_salt_concentration.md", "\n".join(salt_lines) + "\n")
    json_path = reports / "equilibration_diagnostics.json"
    _write_text_atomic(json_path, json.dumps(result, indent=2, ensure_ascii=False))

    windows_path = reports / "equilibration_windows.csv"
    windows_rows = io.StringIO()
    writer = csv.writer(windows_rows, lineterminator="\n")
    writer.writerow(["replica", "assessable", "stable_candidate", "candidate_start_ps", "reason"])
    for item in records:
        writer.writerow([
            item["replica"], item["assessable"], item["stable_candidate"],
            item["candidate_start_ps"], item["reason"],
        ])
    _write_text_atomic(windows_path, windows_rows.getvalue())

    ess_path = reports / "effective_sample_size.csv"
    ess_rows = io.StringIO()
    writer = csv.writer(ess_rows, lineterminator="\n")
    writer.writerow([
        "replica", "observable", "sample_count", "effective_sample_size",
        "mean_previous_window", "mean_final_window", "absolute_change", "threshold", "stable",
    ])
    for item in records:
        for row in item["observables"]:
            writer.writerow([
                item["replica"], row["observable"], row["sample_count"],
                f"{row['effective_sample_size']:.6g}", row["mean_previous_window"],
                row["mean_final_window"], row["absolute_change"], row["threshold"], row["stable"],
            ])
    _write_text_atomic(ess_path, ess_rows.getvalue())

    html_path = reports / "equilibration_report.html"
    rows = "".join(
        "<tr>"
        f"<td>{item['replica']}</td><td>{item['assessable']}</td>"
        f"<td>{item['stable_candidate']}</td><td>{item['candidate_start_ps']}</td>"
        f"<td>{html.escape(str(item['reason']))}</td></tr>"
        for item in records
    )
    _write_text_atomic(
        html_path,
        "<!doctype html><html lang='zh'><meta charset='utf-8'>"
        "<title>AutoGMX 平衡诊断</title><body><h1>平衡区间候选</h1>"
        f"<p>{html.escape(result['interpretation'])}</p>"
        "<table border='1' cellspacing='0' cellpadding='6'><tr>"
        "<th>重复</th><th>可评估</th><th>稳定候选</th><th>候选起点 (ps)</th><th>说明</th>"
        f"</tr>{rows}</table><p>详细有效样本数见 effective_sample_size.csv。</p></body></html>",
    )
    result["files"] = {
        "json": str(json_path), "windows_csv": str(windows_path),
        "ess_csv": str(ess_path), "html": str(html_path),
    }
    return result
