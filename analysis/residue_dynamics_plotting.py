"""Publication figures for selected-residue dynamics.

Distance values are canonical in nm.  Angstrom-only figures are derived from
those same values with the exact factor ten, and dual-unit figures draw one
curve against an nm axis with a linked secondary Angstrom axis.
"""

from __future__ import annotations

import math
from pathlib import Path
import re
import shutil
from typing import Callable, Iterable, Sequence

import numpy as np

from analysis.plotting import COLORBLIND, _publication_style, _save_figure
from analysis.residue_dynamics import RESIDUE_DYNAMICS_METRICS
from workflow.errors import WorkflowCancelled


_ANGLE_NAMES = ("phi", "psi", "chi1", "chi2", "chi3", "chi4")
_FORMATS = (".svg", ".pdf", ".tiff", ".png")


def _safe_key(value: object) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value)).strip("._-")
    return text or "residue"


def _check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise WorkflowCancelled("重点残基图表生成已安全停止。")


def _selected_keys(result: object) -> tuple[str, ...]:
    metadata = getattr(result, "metadata", {})
    raw = metadata.get("selected_keys", ()) if isinstance(metadata, dict) else ()
    keys = tuple(str(value) for value in raw)
    if keys:
        return keys
    return tuple(
        dict.fromkeys(
            str(row.get("residue_key", ""))
            for row in getattr(result, "timeseries_rows", ())
            if str(row.get("residue_key", ""))
        )
    )


def _identity(rows: Sequence[dict[str, object]], key: str) -> str:
    row = next((item for item in rows if str(item.get("residue_key")) == key), None)
    if row is None:
        return key
    return (
        f"{row.get('chain_label', '?')} "
        f"{row.get('resname', 'UNK')}{row.get('resid', '?')}"
    )


def _reference_label(result: object) -> str:
    reference = getattr(result, "reference", None)
    if reference is None:
        return "reference unknown"
    try:
        return (
            f"reference frame {int(reference.frame_number)} "
            f"({float(reference.time_ps) / 1000.0:g} ns)"
        )
    except (AttributeError, TypeError, ValueError):
        return "reference unknown"


def _matplotlib():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _publication_style()
    return plt


def _attempt_render(
    render: Callable[[], list[Path]],
    output_base: Path,
    *,
    warnings: list[str] | None,
    failed_plot_paths: list[str] | None,
) -> list[Path]:
    """Keep individual plot failures nonfatal when the caller requests detail."""

    try:
        return render()
    except WorkflowCancelled:
        raise
    except Exception as exc:
        if warnings is None and failed_plot_paths is None:
            raise
        intended = tuple(output_base.with_suffix(suffix) for suffix in _FORMATS)
        for path in intended:
            path.unlink(missing_ok=True)
            if failed_plot_paths is not None:
                failed_plot_paths.append(str(path))
        if warnings is not None:
            warnings.append(f"图表 {output_base.name} 生成失败：{exc}")
        return []


def _finite_xy(
    rows: Iterable[dict[str, object]],
    x_column: str,
    y_column: str,
    *,
    scale: float = 1.0,
) -> tuple[np.ndarray, np.ndarray]:
    pairs: list[tuple[float, float]] = []
    for row in rows:
        try:
            x_value = float(row[x_column])
            y_nm = float(row[y_column])
        except (KeyError, TypeError, ValueError):
            continue
        y_value = y_nm * scale
        if math.isfinite(x_value) and math.isfinite(y_value):
            pairs.append((x_value, y_value))
    if not pairs:
        return np.asarray([], dtype=float), np.asarray([], dtype=float)
    return (
        np.asarray([item[0] for item in pairs], dtype=float),
        np.asarray([item[1] for item in pairs], dtype=float),
    )


def _distance_figure(
    result: object,
    rows: Sequence[dict[str, object]],
    keys: Sequence[str],
    metric_column: str,
    metric_title: str,
    variant: str,
    output_base: Path,
    colors: dict[str, str],
) -> list[Path]:
    plt = _matplotlib()
    fig, axis = plt.subplots(figsize=(5.4, 3.35), constrained_layout=True)
    scale = 10.0 if variant == "angstrom" else 1.0
    rendered = 0
    for key in keys:
        key_rows = [row for row in rows if str(row.get("residue_key")) == key]
        x_values, y_values = _finite_xy(
            key_rows, "time_ns", metric_column, scale=scale
        )
        if not x_values.size:
            continue
        axis.plot(
            x_values,
            y_values,
            linewidth=1.15,
            color=colors[key],
            label=_identity(rows, key),
        )
        rendered += 1
    if not rendered:
        plt.close(fig)
        return []
    axis.set_xlabel("Time (ns)")
    if variant == "angstrom":
        axis.set_ylabel(f"{metric_title} (Å)")
    else:
        axis.set_ylabel(f"{metric_title} (nm)")
    if variant == "dual_unit":
        secondary = axis.secondary_yaxis(
            "right", functions=(lambda nm: nm * 10.0, lambda angstrom: angstrom / 10.0)
        )
        secondary.set_ylabel(f"{metric_title} (Å)")
    axis.set_title(f"{metric_title}; {_reference_label(result)}")
    axis.legend(loc="best")
    try:
        return _save_figure(fig, output_base)
    finally:
        plt.close(fig)


def _rmsf_figure(
    result: object,
    rows: Sequence[dict[str, object]],
    keys: Sequence[str],
    variant: str,
    output_base: Path,
    colors: dict[str, str],
) -> list[Path]:
    plt = _matplotlib()
    fig, axis = plt.subplots(figsize=(5.4, 3.35), constrained_layout=True)
    scale = 10.0 if variant == "angstrom" else 1.0
    rendered = 0
    for key in keys:
        atom_rows = [
            row
            for row in rows
            if str(row.get("residue_key")) == key and row.get("row_type") == "atom"
        ]
        x_values, y_values = _finite_xy(
            atom_rows, "atom_index", "rmsf_nm", scale=scale
        )
        if not x_values.size:
            continue
        axis.plot(
            x_values,
            y_values,
            marker="o",
            markersize=3.0,
            linewidth=1.05,
            color=colors[key],
            label=_identity(rows, key),
        )
        summary_row = next(
            (
                row
                for row in rows
                if str(row.get("residue_key")) == key
                and row.get("row_type") == "residue_summary"
            ),
            None,
        )
        if summary_row is not None:
            try:
                summary_value = float(summary_row["rmsf_nm"]) * scale
            except (KeyError, TypeError, ValueError):
                summary_value = float("nan")
            if math.isfinite(summary_value):
                axis.axhline(
                    summary_value,
                    color=colors[key],
                    linestyle="--",
                    linewidth=0.8,
                    alpha=0.72,
                    label=f"{_identity(rows, key)} residue RMS",
                )
        rendered += 1
    if not rendered:
        plt.close(fig)
        return []
    axis.set_xlabel("TPR atom index (zero-based)")
    axis.set_ylabel("Heavy-atom RMSF (Å)" if variant == "angstrom" else "Heavy-atom RMSF (nm)")
    if variant == "dual_unit":
        secondary = axis.secondary_yaxis(
            "right", functions=(lambda nm: nm * 10.0, lambda angstrom: angstrom / 10.0)
        )
        secondary.set_ylabel("Heavy-atom RMSF (Å)")
    axis.set_title(f"Heavy-atom RMSF; {_reference_label(result)}")
    axis.legend(loc="best")
    try:
        return _save_figure(fig, output_base)
    finally:
        plt.close(fig)


def _angle_figure(
    result: object,
    rows: Sequence[dict[str, object]],
    keys: Sequence[str],
    angle_name: str,
    *,
    unwrapped: bool,
    output_base: Path,
    colors: dict[str, str],
) -> list[Path]:
    plt = _matplotlib()
    fig, axis = plt.subplots(figsize=(5.4, 3.35), constrained_layout=True)
    column = f"{angle_name}_{'unwrapped_' if unwrapped else ''}deg"
    rendered = 0
    for key in keys:
        key_rows = [row for row in rows if str(row.get("residue_key")) == key]
        x_values, y_values = _finite_xy(key_rows, "time_ns", column)
        if not x_values.size:
            continue
        axis.plot(
            x_values,
            y_values,
            linewidth=1.05,
            color=colors[key],
            label=_identity(rows, key),
        )
        rendered += 1
    if not rendered:
        plt.close(fig)
        return []
    axis.set_xlabel("Time (ns)")
    axis.set_ylabel(f"{angle_name} angle (degrees)")
    if not unwrapped:
        axis.set_ylim(-180.0, 180.0)
        axis.set_yticks((-180, -90, 0, 90, 180))
    qualifier = "unwrapped for continuity" if unwrapped else "raw periodic [-180°, 180°)"
    axis.set_title(f"{angle_name} ({qualifier}); {_reference_label(result)}")
    axis.legend(loc="best")
    try:
        return _save_figure(fig, output_base)
    finally:
        plt.close(fig)


def plot_residue_dynamics(
    result: object,
    plots_dir: Path,
    *,
    residue_keys: Sequence[str] | None = None,
    include_combined: bool = True,
    cancelled: Callable[[], bool] | None = None,
    warnings: list[str] | None = None,
    failed_plot_paths: list[str] | None = None,
) -> list[Path]:
    """Render combined and per-residue publication outputs.

    The optional keyword arguments support safe incremental orchestration; the
    two-argument public call always renders the complete result.
    """

    plots_dir = Path(plots_dir)
    metadata = getattr(result, "metadata", {})
    raw_metrics = (
        metadata.get("requested_metrics", RESIDUE_DYNAMICS_METRICS)
        if isinstance(metadata, dict)
        else RESIDUE_DYNAMICS_METRICS
    )
    requested_metrics = {
        str(metric)
        for metric in raw_metrics
        if str(metric) in RESIDUE_DYNAMICS_METRICS
    }
    all_keys = _selected_keys(result)
    requested = set(all_keys if residue_keys is None else (str(key) for key in residue_keys))
    keys = tuple(key for key in all_keys if key in requested)
    if not keys:
        return []
    # Incremental runs copy previously validated per-residue plots into a
    # staging directory.  Rebuild every directory that belongs to the current
    # render request so a now-unavailable angle cannot leave a stale figure in
    # the new manifest.  Directories for removed residues are intentionally
    # retained as historical per-residue artifacts, but callers do not include
    # them in the active manifest.
    directories_to_rebuild: list[Path] = []
    if include_combined:
        directories_to_rebuild.append(plots_dir / "combined")
    directories_to_rebuild.extend(
        plots_dir / "by_residue" / _safe_key(key) for key in keys
    )
    for directory in directories_to_rebuild:
        _check_cancelled(cancelled)
        if directory.is_symlink():
            directory.unlink()
        elif directory.exists():
            shutil.rmtree(directory)
    colors = {
        key: COLORBLIND[index % len(COLORBLIND)] for index, key in enumerate(all_keys)
    }
    timeseries_rows = tuple(getattr(result, "timeseries_rows", ()))
    rmsf_rows = tuple(getattr(result, "rmsf_rows", ()))
    outputs: list[Path] = []

    targets: list[tuple[Path, tuple[str, ...]]] = []
    if include_combined:
        targets.append((plots_dir / "combined", all_keys))
    targets.extend(
        (plots_dir / "by_residue" / _safe_key(key), (key,)) for key in keys
    )
    for directory, target_keys in targets:
        for metric_column, metric_stem, metric_title in (
            ("rmsd_nm", "rmsd", "Heavy-atom RMSD"),
            ("com_displacement_nm", "com_displacement", "Heavy-atom COM displacement"),
        ):
            if metric_stem not in requested_metrics:
                continue
            for variant in ("nm", "angstrom", "dual_unit"):
                _check_cancelled(cancelled)
                output_base = directory / f"{metric_stem}_{variant}"
                outputs.extend(
                    _attempt_render(
                        lambda: _distance_figure(
                            result,
                            timeseries_rows,
                            target_keys,
                            metric_column,
                            metric_title,
                            variant,
                            output_base,
                            colors,
                        ),
                        output_base,
                        warnings=warnings,
                        failed_plot_paths=failed_plot_paths,
                    )
                )
        if "rmsf" in requested_metrics:
            for variant in ("nm", "angstrom", "dual_unit"):
                _check_cancelled(cancelled)
                output_base = directory / f"rmsf_{variant}"
                outputs.extend(
                    _attempt_render(
                        lambda: _rmsf_figure(
                            result,
                            rmsf_rows,
                            target_keys,
                            variant,
                            output_base,
                            colors,
                        ),
                        output_base,
                        warnings=warnings,
                        failed_plot_paths=failed_plot_paths,
                    )
                )
        if "dihedrals" in requested_metrics:
            for angle_name in _ANGLE_NAMES:
                for unwrapped in (False, True):
                    _check_cancelled(cancelled)
                    qualifier = "unwrapped" if unwrapped else "raw"
                    output_base = directory / f"{angle_name}_{qualifier}"
                    outputs.extend(
                        _attempt_render(
                            lambda: _angle_figure(
                                result,
                                timeseries_rows,
                                target_keys,
                                angle_name,
                                unwrapped=unwrapped,
                                output_base=output_base,
                                colors=colors,
                            ),
                            output_base,
                            warnings=warnings,
                            failed_plot_paths=failed_plot_paths,
                        )
                    )
    return outputs


__all__ = ["plot_residue_dynamics"]
