"""Qt-free, status-aware plots for :mod:`analysis.comparison` results."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import shutil
import stat
import tempfile
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg", force=True)
import matplotlib.pyplot as plt
import numpy as np

from analysis.comparison import (
    ComparisonCancelled, ComparisonResult, NumericSeries,
    _atomic_write_text, _validated_system_colors,
)
from analysis.plotting import COLORBLIND, publication_style, save_figure_formats


_REFERENCE_COLOR = "#222222"
_COMPARATOR_COLOR = COLORBLIND[0]
_DIFFERENCE_COLOR = COLORBLIND[2]
_WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


def _check_cancelled(cancelled: Callable[[], object] | None) -> None:
    if cancelled is not None and cancelled():
        raise ComparisonCancelled("comparison plotting cancelled")


def _component(value: object, fallback: str) -> str:
    """Return a readable, injective-enough directory component for an identity.

    The slug intentionally remains easy to inspect, while the digest is made
    from the complete *raw* Unicode identity.  Therefore two values that
    sanitize alike (for example ``cmp/a`` and ``cmp_a``) never share output
    files.
    """
    raw = "" if value is None else str(value)
    text = unicodedata.normalize("NFKC", raw).strip()
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip(" ._")
    if not safe:
        safe = fallback
    if safe.upper() in _WINDOWS_RESERVED_NAMES:
        safe = f"_{safe}"
    digest = hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()[:12]
    return f"{safe[:80]}--{digest}"


def _absolute(path: Path) -> Path:
    return Path(os.path.abspath(path))


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _is_link_or_reparse(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    if callable(is_junction) and is_junction():
        return True
    try:
        attributes = getattr(path.lstat(), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _contains_link(path: Path, root: Path) -> bool:
    candidate = _absolute(path)
    boundary = _absolute(root)
    while True:
        if candidate.exists() and _is_link_or_reparse(candidate):
            return True
        if candidate == boundary:
            return False
        if candidate.parent == candidate or not _inside(candidate, boundary):
            return True
        candidate = candidate.parent


def _target_directory(
    output_root: Path,
    metric: object,
    target: object,
    leaf: object | None = None,
) -> Path:
    root = _absolute(Path(output_root))
    if root.exists() and _is_link_or_reparse(root):
        raise ValueError("comparison output root must not be a link or reparse point")
    directory = root / _component(metric, "metric") / _component(target, "target")
    if leaf is not None:
        directory /= _component(leaf, "item")
    if not _inside(directory, root) or _contains_link(directory, root):
        raise ValueError("comparison plot target is unsafe")
    directory.mkdir(parents=True, exist_ok=True)
    if _contains_link(directory, root):
        raise ValueError("comparison plot target contains a link or reparse point")
    return directory


def _validate_output_directory(directory: Path, output_root: Path) -> None:
    """Recheck the complete writable path immediately before publication."""
    root = _absolute(Path(output_root))
    candidate = _absolute(directory)
    if not _inside(candidate, root) or _contains_link(candidate, root):
        raise ValueError("comparison plot target contains a link or reparse point")


def _finite_xy(series: NumericSeries | None) -> tuple[np.ndarray, np.ndarray] | None:
    if series is None or len(series.x) != len(series.y):
        return None
    try:
        x = np.asarray(series.x, dtype=float)
        y = np.asarray(series.y, dtype=float)
    except (TypeError, ValueError, OverflowError):
        return None
    if x.ndim != 1 or y.ndim != 1:
        return None
    finite = np.isfinite(x) & np.isfinite(y)
    if int(finite.sum()) < 2:
        return None
    return x[finite], y[finite]


def _time_x(series: NumericSeries, values: np.ndarray) -> tuple[np.ndarray, str]:
    # Keep the explicit token semantics used by Task 2 alignment: full XVG
    # labels such as ``Time (ps)`` and ``Time (ns)`` are units, not literals
    # to wrap a second time in an axis label.
    unit = _time_unit(series.x_unit)
    if unit == "ps":
        return values / 1000.0, "Time (ns)"
    if unit == "ns":
        return values, "Time (ns)"
    return values, f"Time ({series.x_unit})" if series.x_unit else "Time"


def _time_unit(label: object) -> str | None:
    text = str(label or "").casefold()
    if "picosecond" in text or _has_unit_token(text, "ps"):
        return "ps"
    if "nanosecond" in text or _has_unit_token(text, "ns"):
        return "ns"
    return None


def _has_unit_token(text: str, token: str) -> bool:
    separators = " \t\r\n()[]{}_/,-"
    padded = f" {text} "
    start = 0
    while True:
        index = padded.find(token, start)
        if index < 0:
            return False
        if padded[index - 1] in separators and padded[index + len(token)] in separators:
            return True
        start = index + len(token)


def _save(
    fig: Any,
    output_base: Path,
    *,
    output_root: Path,
    cancelled: Callable[[], object] | None,
    warning_messages: list[str] | None,
) -> list[Path]:
    try:
        return save_figure_formats(
            fig,
            output_base,
            before_save=lambda: _check_cancelled(cancelled),
            before_publish=lambda directory: _validate_output_directory(directory, output_root),
            warning_messages=warning_messages,
        )
    finally:
        plt.close(fig)


def _overlay_figure(
    result: ComparisonResult,
    reference: tuple[np.ndarray, np.ndarray],
    comparator: tuple[np.ndarray, np.ndarray],
    reference_color: str = _REFERENCE_COLOR,
    comparator_color: str = _COMPARATOR_COLOR,
) -> Any:
    ref_x, ref_y = reference
    cmp_x, cmp_y = comparator
    if result.key.metric != "rmsf":
        ref_x, x_label = _time_x(result.reference_series, ref_x)  # type: ignore[arg-type]
        cmp_x, _ = _time_x(result.comparator_series, cmp_x)  # type: ignore[arg-type]
    else:
        x_label = "Residue / atom index"
    common_start = max(float(ref_x.min()), float(cmp_x.min()))
    common_end = min(float(ref_x.max()), float(cmp_x.max()))
    if common_start >= common_end:
        return None
    ref_keep = (ref_x >= common_start) & (ref_x <= common_end)
    cmp_keep = (cmp_x >= common_start) & (cmp_x <= common_end)
    if not ref_keep.any() or not cmp_keep.any():
        return None
    with publication_style():
        fig, ax = plt.subplots(figsize=(4.2, 2.8))
        ax.plot(
            ref_x[ref_keep], ref_y[ref_keep], color=reference_color, linewidth=1.8, linestyle="-",
            label=f"Reference: {result.reference_dataset_id}", zorder=3,
        )
        ax.plot(
            cmp_x[cmp_keep], cmp_y[cmp_keep], color=comparator_color, linewidth=1.1, linestyle="--",
            label=f"Comparator: {result.comparator_dataset_id}", alpha=0.9,
        )
        ax.set_xlabel(x_label)
        ax.set_xlim(common_start, common_end)
        ax.set_ylabel(result.key.unit or result.reference_series.y_unit)  # type: ignore[union-attr]
        ax.set_title(f"{result.key.metric.upper()} — {result.key.target}")
        ax.legend()
        fig.tight_layout()
    return fig


def _plot_style(result: ComparisonResult, system_colors: Mapping[str, str] | None) -> dict[str, object]:
    style = result.metadata.get("plot_style", {})
    saved = style.get("system_colors", {}) if isinstance(style, Mapping) else {}
    ids = (result.reference_dataset_id, result.comparator_dataset_id)
    colors = {key: value for key, value in saved.items() if key in ids} if isinstance(saved, Mapping) else {}
    if system_colors is not None:
        colors.update({key: value for key, value in system_colors.items() if key in ids})
    colors = _validated_system_colors(list(colors.items()), ids)
    colors.setdefault(ids[0], _REFERENCE_COLOR)
    colors.setdefault(ids[1], _COMPARATOR_COLOR.upper())
    provenance = result.metadata.get("provenance", {})
    provenance = provenance if isinstance(provenance, Mapping) else {}
    sources = {}
    for role in ("reference", "comparator"):
        source = provenance.get(role, result.metadata.get(f"{role}_provenance", {}))
        sources[role] = source if isinstance(source, Mapping) else {}
    return {
        "system_colors": colors,
        "line_styles": {"reference": "-", "comparator": "--"},
        "common_range": None,
        "coordinate_policy": "native samples cropped independently; no interpolation or extrapolation",
        "source_result_keys": {role: source.get("result_key") for role, source in sources.items()},
        "source_run_ids": {role: source.get("run_id") for role, source in sources.items()},
        "output_hashes": {},
    }


def _render_overlay(
    result: ComparisonResult,
    output_root: Path,
    *,
    system_colors: Mapping[str, str] | None = None,
    cancelled: Callable[[], object] | None = None,
    warning_messages: list[str] | None = None,
    plot_style_manifest: dict[str, object] | None = None,
    legacy_owner: bool = True,
) -> list[Path]:
    """Render native data once, retaining legacy formats and pairwise PNG/SVG."""
    _check_cancelled(cancelled)
    style = _plot_style(result, system_colors)
    if plot_style_manifest is not None:
        plot_style_manifest.update(style)
    reference = _finite_xy(result.reference_series)
    comparator = _finite_xy(result.comparator_series)
    if result.status != "ok" or reference is None or comparator is None:
        style["reason"] = (result.warning or result.status) if result.status != "ok" else "INVALID_PLOT_SERIES"
        if reference is not None and comparator is not None:
            ref_x, cmp_x = reference[0], comparator[0]
            if result.key.metric != "rmsf":
                ref_x, _ = _time_x(result.reference_series, ref_x)
                cmp_x, _ = _time_x(result.comparator_series, cmp_x)
            if max(ref_x.min(), cmp_x.min()) >= min(ref_x.max(), cmp_x.max()):
                style["reason"] = "NO_COMMON_PLOT_RANGE"
        if plot_style_manifest is not None:
            plot_style_manifest.update(style)
        return []
    colors = style["system_colors"]
    fig = _overlay_figure(result, reference, comparator,
                          colors[result.reference_dataset_id], colors[result.comparator_dataset_id])
    if fig is None:
        style["reason"] = "NO_COMMON_PLOT_RANGE"
        if warning_messages is not None:
            warning_messages.append(f"{result.key.identity}: NO_COMMON_PLOT_RANGE")
        if plot_style_manifest is not None:
            plot_style_manifest.update(style)
        return []
    style["common_range"] = [float(value) for value in fig.axes[0].get_xlim()]
    style["x_label"] = fig.axes[0].get_xlabel()
    style["reason"] = None
    paths: list[Path] = []
    scratch = None
    try:
        if legacy_owner:
            directory = _target_directory(output_root, result.key.metric, result.key.target, result.comparator_dataset_id)
        else:
            _validate_output_directory(_absolute(output_root), output_root)
            Path(output_root).mkdir(parents=True, exist_ok=True)
            scratch = tempfile.TemporaryDirectory(prefix=".pairwise-", dir=output_root)
            directory = Path(scratch.name)
        sources = _save(fig, directory / "overlay", output_root=output_root,
                        cancelled=cancelled, warning_messages=warning_messages)
        if legacy_owner:
            paths.extend(sources)
        pair = _absolute(output_root) / "plots" / (
            _component(result.reference_dataset_id, "reference") + "_vs_" +
            _component(result.comparator_dataset_id, "comparator")
        )
        _validate_output_directory(pair, output_root)
        pair.mkdir(parents=True, exist_ok=True)
        _validate_output_directory(pair, output_root)
        output_kind = result.key.output_kind or "default"
        name = (_component(result.key.metric, "metric") + "__" +
                _component(result.key.target, "target") + "__" +
                _component(output_kind, "output") + "_overlay")
        for source in sources:
            if source.suffix not in (".png", ".svg"):
                continue
            target = pair / (name + source.suffix)
            temporary = None
            try:
                _check_cancelled(cancelled)
                with tempfile.NamedTemporaryFile(dir=pair, prefix=".overlay.", suffix=".tmp", delete=False) as handle:
                    temporary = handle.name
                    handle.write(source.read_bytes())
                    handle.flush()
                    os.fsync(handle.fileno())
                _check_cancelled(cancelled)
                _validate_output_directory(pair, output_root)
                os.replace(temporary, target)
                temporary = None
                paths.append(target)
            finally:
                if temporary is not None:
                    os.unlink(temporary)
    except ComparisonCancelled:
        raise
    except (OSError, ValueError) as exc:
        style["reason"] = f"PLOT_OUTPUT_FAILED: {exc}"
        if warning_messages is not None:
            warning_messages.append(str(style["reason"]))
    finally:
        plt.close(fig)
        if scratch is not None:
            scratch.cleanup()
        style["output_hashes"] = {
            path.relative_to(_absolute(output_root)).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in paths
        }
        if plot_style_manifest is not None:
            plot_style_manifest.update(style)
    return paths


def _legacy_plot_owners(results: Sequence[ComparisonResult]) -> set[tuple[str, str, str]]:
    """Assign each legacy metric/target/comparator alias to one stable identity."""
    owners: dict[tuple[str, str, str], tuple[str, str, str]] = {}
    for result in results:
        if result.status != "ok":
            continue
        alias = (result.key.metric, result.key.target, result.comparator_dataset_id)
        identity = (result.key.identity, result.reference_dataset_id, result.comparator_dataset_id)
        owners[alias] = min(identity, owners.get(alias, identity))
    return set(owners.values())


def _owns_legacy(result: ComparisonResult, owners: set[tuple[str, str, str]]) -> bool:
    return (result.key.identity, result.reference_dataset_id, result.comparator_dataset_id) in owners


def write_plot_manifest(
    manifest: Mapping[str, object], output_root: Path,
    *, cancelled: Callable[[], object] | None = None,
) -> Path:
    """Atomically publish portable plot provenance, checking links and cancellation."""
    root = _absolute(output_root)
    _validate_output_directory(root, root)
    _check_cancelled(cancelled)
    root.mkdir(parents=True, exist_ok=True)
    def portable(value: object) -> object:
        if isinstance(value, Path):
            return value.relative_to(root).as_posix()
        if isinstance(value, Mapping):
            return {key: portable(child) for key, child in value.items()}
        if isinstance(value, (tuple, list)):
            return [portable(child) for child in value]
        return value
    def before_replace() -> None:
        _check_cancelled(cancelled)
        _validate_output_directory(root, root)
    path = root / "plot_manifest.json"
    _atomic_write_text(path, json.dumps(portable(manifest), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                       before_replace=before_replace)
    return path


def rerender_pairwise_plots(
    results: Sequence[ComparisonResult], output_root: Path, system_colors: Mapping[str, str],
    *, cancelled: Callable[[], object] | None = None,
) -> dict[str, object]:
    """Change overlay artifacts only: never discover sources or recalculate results."""
    _check_cancelled(cancelled)
    ids = tuple({dataset_id for row in results for dataset_id in (row.reference_dataset_id, row.comparator_dataset_id)})
    colors = _validated_system_colors(list(system_colors.items()), ids)
    warnings: list[str] = []
    root = _absolute(output_root)
    plots: dict[str, object] = {}
    root = _absolute(output_root)
    _validate_output_directory(root, root)
    previous_path = root / "plot_manifest.json"
    if previous_path.exists():
        if _is_link_or_reparse(previous_path):
            raise ValueError("comparison plot manifest must not be a link or reparse point")
        try:
            previous = json.loads(previous_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"cannot preserve existing plot manifest: {exc}") from exc
        if not isinstance(previous, dict) or not isinstance(previous.get("plots"), dict):
            raise ValueError("cannot preserve invalid existing plot manifest")
        plots.update(previous["plots"])
    root.mkdir(parents=True, exist_ok=True)
    # Same-filesystem staging: cancellation before commit never touches outputs.
    # Commit publishes the manifest last; any caught failure restores every file.
    with tempfile.TemporaryDirectory(prefix=".rerender-", dir=root) as temporary:
        stage = Path(temporary)
        owners = _legacy_plot_owners(results)
        for result in results:
            style: dict[str, object] = {}
            paths = _render_overlay(result, stage, system_colors=colors, cancelled=cancelled,
                                    warning_messages=warnings, plot_style_manifest=style,
                                    legacy_owner=_owns_legacy(result, owners))
            if str(style.get("reason", "")).startswith("PLOT_OUTPUT_FAILED"):
                raise OSError(str(style["reason"]))
            key = f"{result.key.identity}::{result.comparator_dataset_id}"
            previous_entry = plots.get(key, {})
            plots[key] = {**(previous_entry if isinstance(previous_entry, Mapping) else {}),
                          "overlay": [path.relative_to(stage).as_posix() for path in paths], "plot_style": style}
        manifest = {"schema_version": 1, "plots": plots, "warnings": warnings}
        staged_manifest = write_plot_manifest(manifest, stage, cancelled=cancelled)
        staged_files = [path for path in stage.rglob("*") if path.is_file() and path != staged_manifest]
        staged_files.append(staged_manifest)
        backups: list[tuple[Path, Path | None]] = []
        committed: list[tuple[Path, Path | None]] = []
        for index, path in enumerate(staged_files):
            target = root / path.relative_to(stage)
            _validate_output_directory(target.parent, root)
            if _is_link_or_reparse(target):
                raise ValueError("rerender target must not be a link or reparse point")
            backup = stage / f".backup-{index}" if target.exists() else None
            if backup is not None:
                shutil.copyfile(target, backup)
            backups.append((target, backup))
        _check_cancelled(cancelled)
        try:
            for path, (target, backup) in zip(staged_files, backups):
                _check_cancelled(cancelled)
                _validate_output_directory(target.parent, root)
                target.parent.mkdir(parents=True, exist_ok=True)
                _validate_output_directory(target.parent, root)
                os.replace(path, target)
                committed.append((target, backup))
        except BaseException:
            for target, backup in reversed(committed):
                if backup is None:
                    target.unlink()
                else:
                    os.replace(backup, target)
            raise
        for result in results:
            key = f"{result.key.identity}::{result.comparator_dataset_id}"
            plots[key]["overlay"] = [root / path for path in plots[key]["overlay"]]
        return manifest


def _difference_figure(result: ComparisonResult, x: np.ndarray, delta: np.ndarray) -> Any:
    x_label = "Residue / atom index" if result.key.metric == "rmsf" else "Time (ns)"
    with publication_style():
        fig, ax = plt.subplots(figsize=(4.2, 2.5))
        ax.axhline(0.0, color="#777777", linewidth=0.8, linestyle="--")
        ax.plot(x, delta, color=_DIFFERENCE_COLOR, linewidth=1.2, label="Comparator − Reference")
        ax.set_xlabel(x_label)
        ax.set_ylabel(f"Difference ({result.key.unit})" if result.key.unit else "Difference")
        ax.set_title("Comparator − Reference")
        ax.legend()
        fig.tight_layout()
    return fig


def _distribution_figure(
    result: ComparisonResult,
    reference_y: np.ndarray,
    comparator_y: np.ndarray,
) -> Any:
    with publication_style():
        fig, ax = plt.subplots(figsize=(3.6, 2.6))
        ax.hist(reference_y, bins="auto", density=True, histtype="step", linewidth=1.8,
                color=_REFERENCE_COLOR, label=f"Reference: {result.reference_dataset_id}")
        ax.hist(comparator_y, bins="auto", density=True, histtype="step", linewidth=1.1,
                color=_COMPARATOR_COLOR, label=f"Comparator: {result.comparator_dataset_id}")
        ax.set_xlabel(result.key.unit or "Value")
        ax.set_ylabel("Density")
        ax.set_title("Native-value distributions")
        ax.legend()
        fig.tight_layout()
    return fig


def _rmsf_heatmap_figure(result: ComparisonResult, x: np.ndarray, delta: np.ndarray) -> Any:
    limit = max(float(np.max(np.abs(delta))), np.finfo(float).eps)
    with publication_style():
        fig, ax = plt.subplots(figsize=(4.8, 2.0))
        image = ax.imshow(
            delta[np.newaxis, :], aspect="auto", cmap="coolwarm",
            vmin=-limit, vmax=limit, extent=(x[0], x[-1], 0, 1),
        )
        ax.set_yticks([0.5], ["Comparator − Reference"])
        ax.set_xlabel("Residue / atom index")
        ax.set_title("RMSF signed difference")
        fig.colorbar(image, ax=ax, label=result.key.unit or "Difference", fraction=0.04, pad=0.03)
        fig.tight_layout()
    return fig


def _write_top_changed(
    result: ComparisonResult,
    directory: Path,
    x: np.ndarray,
    delta: np.ndarray,
    *,
    output_root: Path,
    cancelled: Callable[[], object] | None,
) -> Path:
    ref_pairs = _finite_xy(result.reference_series)
    cmp_pairs = _finite_xy(result.comparator_series)
    if ref_pairs is None or cmp_pairs is None:
        raise ValueError("RMSF source series are invalid")
    reference = {float(key): float(value) for key, value in zip(*ref_pairs)}
    comparator = {float(key): float(value) for key, value in zip(*cmp_pairs)}
    rows = [
        (float(index), reference[float(index)], comparator[float(index)], float(change))
        for index, change in zip(x, delta)
        if float(index) in reference and float(index) in comparator
    ]
    rows.sort(key=lambda row: (-abs(row[3]), row[0]))
    path = directory / "top_changed.csv"
    temporary: str | None = None
    try:
        _check_cancelled(cancelled)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=directory,
            prefix=".top_changed.", suffix=".tmp", delete=False,
        ) as handle:
            temporary = handle.name
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(("rank", "residue_or_atom", "reference", "comparator", "difference"))
            for rank, row in enumerate(rows, 1):
                writer.writerow((rank, *row))
            handle.flush()
            os.fsync(handle.fileno())
        _check_cancelled(cancelled)
        _validate_output_directory(directory, output_root)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    return path


def render_metric_comparison(
    result: ComparisonResult,
    output_root: Path,
    *,
    cancelled: Callable[[], object] | None = None,
    warning_messages: list[str] | None = None,
    plot_style_manifest: dict[str, object] | None = None,
    legacy_owner: bool = True,
) -> dict[str, list[Path]]:
    """Render one valid result, returning an empty manifest for local failures."""
    _check_cancelled(cancelled)
    if result.status != "ok":
        if plot_style_manifest is not None:
            _render_overlay(result, output_root, cancelled=cancelled, warning_messages=warning_messages,
                            plot_style_manifest=plot_style_manifest)
        return {}
    reference = _finite_xy(result.reference_series)
    comparator = _finite_xy(result.comparator_series)
    if reference is None or comparator is None:
        return {}
    if not legacy_owner:
        return {"overlay": _render_overlay(
            result, output_root, cancelled=cancelled, warning_messages=warning_messages,
            plot_style_manifest=plot_style_manifest, legacy_owner=False,
        )}
    try:
        aligned_x = np.asarray(result.aligned_time_ns, dtype=float)
        difference = np.asarray(result.difference_series, dtype=float)
    except (TypeError, ValueError, OverflowError):
        return {}
    if (
        aligned_x.ndim != 1 or difference.ndim != 1
        or aligned_x.size < 2 or aligned_x.shape != difference.shape
        or not np.isfinite(aligned_x).all() or not np.isfinite(difference).all()
    ):
        return {}
    if result.key.metric == "rmsf":
        if (
            reference[0].shape != comparator[0].shape
            or not np.array_equal(reference[0], comparator[0])
            or not np.array_equal(reference[0], aligned_x)
        ):
            return {}
    try:
        directory = _target_directory(
            output_root,
            result.key.metric,
            result.key.target,
            result.comparator_dataset_id,
        )
    except (OSError, ValueError) as exc:
        if warning_messages is not None:
            warning_messages.append(f"plot output rejected for {result.key.identity}: {exc}")
        return {}
    manifest: dict[str, list[Path]] = {}
    manifest["overlay"] = _render_overlay(
        result, output_root, cancelled=cancelled, warning_messages=warning_messages,
        plot_style_manifest=plot_style_manifest,
    )
    manifest["difference"] = _save(
        _difference_figure(result, aligned_x, difference), directory / "difference",
        output_root=output_root, cancelled=cancelled, warning_messages=warning_messages,
    )
    if result.key.metric == "rmsf":
        manifest["heatmap"] = _save(
            _rmsf_heatmap_figure(result, aligned_x, difference),
            directory / "heatmap", output_root=output_root, cancelled=cancelled,
            warning_messages=warning_messages,
        )
        manifest["top_changed_csv"] = [
            _write_top_changed(
                result, directory, aligned_x, difference,
                output_root=output_root, cancelled=cancelled,
            )
        ]
    else:
        manifest["distribution"] = _save(
            _distribution_figure(result, reference[1], comparator[1]),
            directory / "distribution", output_root=output_root, cancelled=cancelled,
            warning_messages=warning_messages,
        )
    return manifest


def render_summary_heatmap(
    results: Sequence[ComparisonResult],
    output_root: Path,
    *,
    cancelled: Callable[[], object] | None = None,
    warning_messages: list[str] | None = None,
) -> dict[str, list[Path]]:
    """Render Comparator × metric percentage change with masked status cells."""
    _check_cancelled(cancelled)
    if not results:
        return {}
    comparators: list[str] = []
    metrics: list[str] = []
    for result in results:
        _check_cancelled(cancelled)
        if result.comparator_dataset_id not in comparators:
            comparators.append(result.comparator_dataset_id)
        if result.key.identity not in metrics:
            metrics.append(result.key.identity)
    values = np.full((len(comparators), len(metrics)), np.nan, dtype=float)
    statuses = np.full(values.shape, "missing", dtype=object)
    for result in results:
        row = comparators.index(result.comparator_dataset_id)
        column = metrics.index(result.key.identity)
        statuses[row, column] = result.status
        value = result.percentage_change
        if result.status == "ok" and isinstance(value, (int, float)) and math.isfinite(float(value)):
            values[row, column] = float(value)
    masked = np.ma.masked_invalid(values)
    finite = np.abs(values[np.isfinite(values)])
    limit = max(float(finite.max()) if finite.size else 1.0, np.finfo(float).eps)
    try:
        directory = _target_directory(output_root, "summary", "all_metrics")
    except (OSError, ValueError) as exc:
        if warning_messages is not None:
            warning_messages.append(f"summary heatmap output rejected: {exc}")
        return {}
    with publication_style():
        width = max(4.0, 1.15 * len(metrics))
        height = max(2.2, 0.55 * len(comparators) + 1.2)
        fig, ax = plt.subplots(figsize=(width, height))
        cmap = plt.get_cmap("coolwarm").copy()
        cmap.set_bad("#E6E6E6")
        image = ax.imshow(masked, aspect="auto", cmap=cmap, vmin=-limit, vmax=limit)
        ax.set_xticks(range(len(metrics)), metrics, rotation=35, ha="right")
        ax.set_yticks(range(len(comparators)), comparators)
        for row in range(len(comparators)):
            for column in range(len(metrics)):
                text = (
                    f"{values[row, column]:.1f}%"
                    if math.isfinite(values[row, column])
                    else str(statuses[row, column])
                )
                ax.text(column, row, text, ha="center", va="center", fontsize=6)
        ax.set_title("Percentage change relative to Reference")
        fig.colorbar(image, ax=ax, label="Change (%)", fraction=0.035, pad=0.03)
        fig.tight_layout()
    return {
        "summary_heatmap": _save(
            fig, directory / "summary_heatmap", cancelled=cancelled,
            output_root=output_root, warning_messages=warning_messages,
        )
    }
