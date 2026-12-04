"""Evaluate a recorded PLUMED surface at actual trajectory CV samples."""

from __future__ import annotations

import math

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from workflow.errors import ValidationError

from .research_fes_plot import read_fes_grid


def _plumed_bound(raw):
    if raw in {"pi", "+pi", "-pi"}:
        return -math.pi if raw == "-pi" else math.pi
    return float(raw)


def load_surface(path, units):
    fields, table = read_fes_grid(path, len(units))
    settings = {}
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            words = line.split()
            if words[:2] == ["#!", "SET"] and len(words) == 4:
                key, value = words[2:]
                if key in settings and settings[key] != value:
                    raise ValidationError("FES 网格包含冲突的 PLUMED 设置。")
                settings[key] = value
    axes = [np.unique(table[:, dim]) for dim in range(len(fields))]
    shape = tuple(len(axis) for axis in axes)
    indices = tuple(np.searchsorted(axis, table[:, dim]) for dim, axis in enumerate(axes))
    if (min(shape) < 2 or math.prod(shape) != len(table)
            or len(np.unique(np.ravel_multi_index(indices, shape))) != len(table)):
        raise ValidationError("FES 须包含完整的矩形网格，每个坐标只能出现一次。")
    energies = np.empty(shape)
    energies[indices] = table[:, -1]
    energies -= energies.min()
    periodic = {}
    for dim, (field, unit) in enumerate(zip(fields, units)):
        flag = settings.get(f"periodic_{field}")
        if flag is None and unit != "rad":
            continue
        if flag == "false":
            continue
        if flag != "true":
            raise ValidationError(f"FES 缺少 {field} 可识别的周期定义。")
        try:
            lo, hi = (_plumed_bound(settings[f"{side}_{field}"]) for side in ("min", "max"))
        except (KeyError, ValueError) as exc:
            raise ValidationError(f"FES 缺少 {field} 的周期边界。") from exc
        axis = axes[dim]
        if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi
                and math.isclose(axis[0], lo, rel_tol=1e-8, abs_tol=1e-8) and axis[-1] < hi):
            raise ValidationError(f"FES 中 {field} 的周期边界与网格坐标不一致。")
        axes[dim] = np.r_[lo, axis[1:], hi]
        energies = np.concatenate((energies, np.take(energies, [0], axis=dim)), axis=dim)
        periodic[dim] = (lo, hi)
    return fields, periodic, RegularGridInterpolator(axes, energies, bounds_error=False, fill_value=np.nan)


def read_colvar(path, fields):
    header = None
    columns = ["time", *fields]
    rows = []
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            words = line.split()
            if words[:2] == ["#!", "FIELDS"]:
                if (not set(columns).issubset(words[2:]) or len(set(words[2:])) != len(words[2:])
                        or (header is not None and words[2:] != header)):
                    raise ValidationError("COLVAR 缺少网格对应的 CV 和唯一时间列。")
                header = words[2:]
                indices = [header.index(name) for name in columns]
            elif words and not words[0].startswith("#"):
                if header is None or len(words) != len(header):
                    raise ValidationError("COLVAR 含不完整的数据行。")
                try:
                    rows.append([float(words[index]) for index in indices])
                except ValueError as exc:
                    raise ValidationError("COLVAR 含无效的时间或 CV 数值。") from exc
    rows = np.asarray(rows)
    if len(rows) < 2 or not np.isfinite(rows).all() or not np.all(np.diff(rows[:, 0]) > 0):
        raise ValidationError("COLVAR 须包含有限且严格递增的采样时间。")
    return rows


def select_fes_sample(surface, periodic, rows, times, *, bounds, max_energy, tolerance):
    requested, coordinates = rows[:, 0], rows[:, 1:].copy()
    left = np.searchsorted(times, requested - tolerance, side="left")
    right = np.searchsorted(times, requested + tolerance, side="right")
    matched = right > left
    if np.any(right - left > 1) or np.any(np.diff(left[matched]) == 0):
        raise ValidationError("COLVAR 与轨迹时间匹配不唯一，请减小容差。")
    for dim, (lo, hi) in periodic.items():
        coordinates[:, dim] = lo + (coordinates[:, dim] - lo) % (hi - lo)
    energy = surface(coordinates)
    eligible = matched & np.isfinite(energy)
    if bounds is not None:
        for dim, (lo, hi) in enumerate(bounds):
            eligible &= (coordinates[:, dim] >= lo) & (coordinates[:, dim] <= hi)
    if max_energy is not None:
        eligible &= energy <= max_energy
    candidates = np.flatnonzero(eligible)
    if not len(candidates):
        raise ValidationError("指定 FES 区域与能量范围内没有对应原轨迹的实采样帧。")
    best = candidates[np.argmin(energy[candidates])]
    return int(left[best]), int(best), coordinates[best], float(energy[best]), int(len(candidates)), int(matched.sum())
