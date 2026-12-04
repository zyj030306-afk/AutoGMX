"""Offline 3D view of an existing pocket or tunnel analysis."""

import csv
from html import escape

import numpy as np

from workflow.errors import DependencyError, ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import read_bundle

from .research_spatial import structure_universe
from .research_vmd import geometry_scene, structure_scene
from .residue_interactions import _normalized_element


def _coordinates(path, field):
    names = ("x_nm", "y_nm", "z_nm", field)
    try:
        with path.open(newline="", encoding="ascii") as handle:
            records = csv.DictReader(handle)
            if not records.fieldnames or not set(names).issubset(records.fieldnames):
                raise ValidationError(f"{path.name} 缺少三维坐标或着色字段。")
            array = np.asarray([tuple(float(row[name]) for name in names) for row in records]).reshape(-1, 4)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{path.name} 含无效三维数值。") from exc
    if not np.isfinite(array).all():
        raise ValidationError(f"{path.name} 含非有限三维数值。")
    return array.T


def _plotly():
    try:
        import plotly.graph_objects as go
    except ImportError as exc:
        raise DependencyError("打开三维结果需要当前 Python 环境中的 Plotly。") from exc
    return go


_ATOM_PICKER = r"""
const plot = document.getElementById('{plot_id}');
const picked = new Map();
const toolbar = document.createElement('section');
toolbar.setAttribute('aria-label', '原子选择');
toolbar.style.cssText = 'font: 14px system-ui; padding: 12px; display: flex; flex-wrap: wrap; gap: 10px; align-items: center';
plot.before(toolbar);
plot.style.height = 'calc(100vh - 94px)';
const hint = document.createElement('span');
hint.textContent = '点击原子添加或移除，编号按全体系从 1 开始。';
toolbar.append(hint);
const status = document.createElement('output');
status.setAttribute('aria-live', 'polite');
toolbar.append(status);

function button(label, action) {
    const control = document.createElement('button');
    control.type = 'button';
    control.textContent = label;
    control.addEventListener('click', action);
    toolbar.append(control);
    return control;
}

const clear = button('清空', () => { picked.clear(); refresh(); });
const download = button('下载 NDX', () => {
    const ids = Array.from(picked.keys());
    const lines = [];
    for (let offset = 0; offset < ids.length; offset += 15) {
        lines.push(ids.slice(offset, offset + 15).join(' '));
    }
    const url = URL.createObjectURL(new Blob(['[ SelectedAtoms ]\n' + lines.join('\n') + '\n'],
        {type: 'text/plain'}));
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = 'selected-atoms.ndx';
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
});

function refresh() {
    const atoms = Array.from(picked.values());
    const ids = Array.from(picked.keys());
    status.textContent = ids.length ? `已选 ${ids.length} 个：${ids.join(', ')}` : '已选 0 个';
    clear.disabled = download.disabled = !ids.length;
    Plotly.restyle(plot, {
        x: [atoms.map(atom => atom.x)], y: [atoms.map(atom => atom.y)], z: [atoms.map(atom => atom.z)],
        customdata: [ids]
    }, [1]);
}

let pointer, press, hovered;
function rememberAtom(event) {
    if (pointer) hovered = {atom: event.points[0], x: pointer.clientX, y: pointer.clientY};
}
function distance(a, b) {
    return Math.hypot(a.x - b.clientX, a.y - b.clientY);
}
plot.addEventListener('pointermove', event => { pointer = event; }, true);
plot.addEventListener('pointerdown', event => {
    if (event.button !== 0) return;
    pointer = event;
    press = {x: event.clientX, y: event.clientY, id: event.pointerId};
}, true);
plot.addEventListener('pointercancel', () => { press = undefined; });
plot.on('plotly_hover', rememberAtom);
plot.on('plotly_click', rememberAtom);
plot.on('plotly_unhover', () => { hovered = undefined; });
plot.addEventListener('pointerup', event => {
    const start = press;
    press = undefined;
    if (!start || start.id !== event.pointerId || distance(start, event) > 4
        || !hovered || distance(hovered, event) > 6) return;
    const atom = hovered.atom;
    const id = Number(atom.customdata);
    if (!Number.isInteger(id) || id < 1) return;
    if (picked.has(id)) picked.delete(id);
    else picked.set(id, {x: atom.x, y: atom.y, z: atom.z});
    requestAnimationFrame(refresh);
}, true);
refresh();
Plotly.Plots.resize(plot);
"""


def _write_view(figure, title, folder, command, *, post_script=None):
    figure.update_layout(title=title, template="plotly_white",
                         scene={"xaxis_title": "x (nm)", "yaxis_title": "y (nm)", "zaxis_title": "z (nm)",
                                "aspectmode": "data"}, margin={"l": 0, "r": 0, "b": 0, "t": 55})
    command.runner.raise_if_cancelled()
    page = folder / "spatial-view.html"
    figure.write_html(str(page), include_plotlyjs=True, auto_open=False, post_script=post_script)
    return {"html": page}


def render_structure(_method, inputs, params, folder, _gmx, command):
    atoms = structure_universe(inputs["structure"]).atoms
    elements = np.asarray([_normalized_element(value, name) for value, name in zip(
        getattr(atoms, "elements", [None]*len(atoms)), atoms.names,
    )])
    selected = np.ones(len(atoms), dtype=bool) if params["show_hydrogen"] else elements != "H"
    coordinates = atoms.positions[selected].astype(float)/10
    if not len(coordinates) or not np.isfinite(coordinates).all():
        raise ValidationError("构象预览缺少有限的原子坐标。")
    palette = {"C": "#536579", "N": "#2669c6", "O": "#c74639", "H": "#b6c1cc",
               "P": "#bc6129", "S": "#be8d18"}
    colors = [palette.get(element, "#916ab2") for element in elements[selected]]
    visible = atoms[selected]
    labels = [escape(f"{atom.resname} {atom.resid} · {atom.name}") for atom in visible]
    figure = _plotly().Figure()
    figure.add_scatter3d(x=coordinates[:, 0], y=coordinates[:, 1], z=coordinates[:, 2], mode="markers",
                         marker={"color": colors, "size": 3}, customdata=(visible.indices + 1).tolist(), text=labels,
                         hovertemplate="原子 %{customdata} · %{text}<br>x %{x:.3f} nm<br>y %{y:.3f} nm<br>z %{z:.3f} nm<extra></extra>",
                         showlegend=False)
    figure.add_scatter3d(x=[], y=[], z=[], mode="markers", customdata=[], showlegend=False,
                         marker={"color": "#e36a19", "size": 7}, hovertemplate="已选原子 %{customdata}<extra></extra>")
    files = _write_view(figure, "单帧构象", folder, command, post_script=_ATOM_PICKER)
    files.update(structure_scene(folder, inputs["structure"], params["show_hydrogen"]))
    return files, {
        "quantity": "interactive_structure_coordinates", "atoms": len(atoms), "displayed_atoms": len(coordinates),
        "atom_picking": "one_based_system_order",
    }


def render_spatial_result(_method, inputs, params, folder, _gmx, command):
    if len(inputs) != 1:
        raise ValidationError("请选择一份口袋体积或通道分析结果。")
    role, source = next(iter(inputs.items()))
    kinds = {"pocket": DataType.POCKET_VOLUME, "tunnel": DataType.TUNNEL,
             "pocket_catalog": DataType.POCKET_CATALOG, "tunnel_series": DataType.TUNNEL_SERIES}
    kind = kinds[role]
    is_pocket = role in {"pocket", "pocket_catalog"}
    bundle, files = read_bundle(source, kind)
    meta = bundle["metadata"]
    seed = meta.get("seed_nm")
    overlay_key = "occupancy" if is_pocket else "centerline"
    obstacle_key, outlet = "obstacles", None
    if role == "pocket_catalog":
        rank = params["candidate_rank"]
        seeds = meta.get("candidate_seeds_nm", [])
        overlay_key = f"candidate-{rank:02d}"
        if not isinstance(seeds, list) or rank > len(seeds) or overlay_key not in files:
            raise ValidationError("口袋结果中没有指定排名的候选。")
        seed = seeds[rank-1]
    if role == "tunnel_series":
        selected_exit = params["tunnel_exit"]
        if selected_exit == "first_open":
            outlet = meta.get("representative_exit_face", meta.get("exit_face"))
        else:
            outlet = selected_exit
            if "representative_by_exit" in meta or outlet != meta.get("exit_face"):
                obstacle_key, overlay_key = f"obstacles/{outlet}", f"centerline/{outlet}"
    if obstacle_key not in files or overlay_key not in files:
        if outlet is not None:
            raise ValidationError(f"结果中没有出口 {outlet} 的开放构象。")
        raise ValidationError("该结果没有可预览的空间通道或口袋。")
    obstacles = _coordinates(files[obstacle_key], "radius_nm")
    x, y, z, radii = obstacles
    figure = _plotly().Figure()
    figure.add_scatter3d(x=x, y=y, z=z, name="参考帧障碍原子", mode="markers",
                         marker={"color": "#50657a", "size": 2, "opacity": .3},
                         customdata=radii, hovertemplate="原子半径 %{customdata:.3f} nm<extra></extra>")
    overlay = _coordinates(files[overlay_key], "frame_fraction" if is_pocket else "center_clearance_nm")
    if is_pocket:
        x, y, z, fraction = overlay
        if len(x):
            figure.add_scatter3d(x=x, y=y, z=z, name="口袋体素", mode="markers",
                                 marker={"size": 3, "color": fraction, "colorscale": "Viridis", "cmin": 0,
                                         "cmax": 1, "colorbar": {"title": "占据比例"}},
                                 hovertemplate="体素占据 %{marker.color:.1%}<extra></extra>")
    else:
        x, y, z, clearance = overlay
        if len(x):
            figure.add_scatter3d(x=x, y=y, z=z, name="通道中心线", mode="lines+markers",
                                 line={"color": "#027e86", "width": 5},
                                 marker={"size": 4, "color": clearance, "colorscale": "Viridis",
                                         "colorbar": {"title": "中心净空 (nm)"}},
                                 hovertemplate="中心净空 %{marker.color:.3f} nm<extra></extra>")
    if not isinstance(seed, list) or len(seed) != 3 or any(
        type(value) not in (int, float) or not -1e5 <= value <= 1e5 for value in seed
    ):
        raise ValidationError("结果清单缺少有效的网格种子坐标。")
    figure.add_scatter3d(x=[seed[0]], y=[seed[1]], z=[seed[2]], name="种子", mode="markers",
                         marker={"color": "#d05228", "symbol": "diamond", "size": 6})
    title = ("候选口袋体素" if role == "pocket_catalog" else "口袋体素占据") if is_pocket else "通道中心线"
    if outlet is not None:
        title = f"{title} · {outlet}"
    rendered = _write_view(figure, title, folder, command)
    rendered.update(geometry_scene(folder, obstacles[:3].T, overlay, seed, is_pocket))
    return rendered, {
        "quantity": "interactive_spatial_geometry", "source": kind.value,
        "reference": "first_open_frame" if role == "tunnel_series" else "reference_or_first_analyzed_frame",
        **({"candidate_rank": rank} if role == "pocket_catalog" else {}),
        **({"exit_face": outlet} if outlet is not None else {}),
    }
