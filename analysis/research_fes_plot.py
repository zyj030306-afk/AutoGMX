"""Render a verified one- or two-dimensional PLUMED free-energy grid."""

from __future__ import annotations

import csv
import re

import numpy as np

from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import read_bundle


def read_fes_grid(path, dimensions):
    header, records = None, []
    with path.open(encoding="utf-8-sig") as stream:
        for raw in stream:
            line = raw.strip()
            if line.startswith("#! FIELDS "):
                fields = tuple(line.split()[2:])
                if (len(fields) <= dimensions or fields[dimensions] != "file.free"
                        or len(set(fields)) != len(fields) or (header is not None and fields != header)):
                    raise ValidationError("FES 网格缺少唯一的 CV 和 file.free 列。")
                header = fields
            elif line and not line.startswith("#"):
                values = line.split()
                if header is None or len(values) != len(header) or len(records) >= 501**2:
                    raise ValidationError("FES 数据行或网格规模无效。")
                try:
                    records.append([float(v) for v in values[:dimensions+1]])
                except ValueError as exc:
                    raise ValidationError("FES 坐标或自由能不是数值。") from exc
    if header is None or len(records) < 2:
        raise ValidationError("FES 网格至少需要两个数据点。")
    table = np.asarray(records)
    if not np.isfinite(table).all():
        raise ValidationError("FES 包含非有限坐标或自由能。")
    return header[:dimensions], table


def run_fes_plot(_method, inputs, params, folder, _gmx, _command):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    manifest, files = read_bundle(inputs["fes"], DataType.FES)
    meta = manifest["metadata"]
    if (meta.get("estimator") != "plumed_sum_hills" or meta.get("quantity") != "relative_fes"
            or meta.get("energy_unit") != "kJ/mol" or "fes" not in files):
        raise ValidationError("请绑定含来源和 kJ/mol 单位的已登记 PLUMED FES。")
    units = meta.get("cv_units")
    if (not isinstance(units, list) or len(units) not in (1, 2)
            or not all(unit in {"nm", "rad", "dimensionless", "nm²"} for unit in units)):
        raise ValidationError("FES 绘图支持带已知单位的一维或二维网格。")
    fields, data = read_fes_grid(files["fes"], len(units))
    labels = [field if unit == "dimensionless" else f"{field} ({unit})" for field, unit in zip(fields, units)]
    fig = Figure(figsize=(7, 4.8), layout="constrained")
    FigureCanvasAgg(fig)
    axis = fig.subplots()
    x, y = np.unique(data[:, 0]), None
    axis.set(xlabel=labels[0], title=params["title"])
    if len(units) == 1:
        order = np.argsort(data[:, 0])
        if len(x) != len(data):
            raise ValidationError("一维 FES 网格含重复坐标。")
        axis.plot(data[order, 0], data[order, 1], color="#175a77")
        axis.set_ylabel("Relative free energy (kJ/mol)")
    else:
        y = np.unique(data[:, 1])
        if len(x) < 2 or len(y) < 2 or len(data) != len(x)*len(y):
            raise ValidationError("二维 FES 需要完整的矩形网格。")
        i = np.searchsorted(x, data[:, 0])
        j = np.searchsorted(y, data[:, 1])
        if len(np.unique(i + len(x)*j)) != len(data):
            raise ValidationError("二维 FES 网格含重复坐标。")
        free_energy = np.empty((len(y), len(x)))
        free_energy[j, i] = data[:, 2]
        mesh = axis.pcolormesh(x, y, free_energy, shading="auto", cmap=params["colormap"])
        axis.set_ylabel(labels[1])
        fig.colorbar(mesh, ax=axis, label="Relative free energy (kJ/mol)")
    outputs = {ext: folder / f"fes.{ext}" for ext in ("png", "svg", "pdf")}
    for path in outputs.values():
        fig.savefig(path, dpi=params["dpi"])
    table = outputs["csv"] = folder / "fes.csv"
    with table.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow([*(re.sub(r"[^\w.]", "_", name) for name in fields), "free_energy_kj_mol"])
        writer.writerows(data)
    return outputs, {"quantity": "relative_fes_visualization", "source_method": meta.get("source_method"),
                     "cv_fields": list(fields), "cv_units": units, "grid_shape": [len(x), len(y)] if y is not None else [len(x)]}
