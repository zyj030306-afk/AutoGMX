"""Checkpointed whole-trajectory MP4 rendering for the analysis module."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Callable


DEFAULT_SELECTION = (
    "not (resname SOL WAT HOH TIP3 TIP3P TIP4P SPC SPCE NA CL K MG CA)"
)


class AnimationUnavailable(RuntimeError):
    """A trajectory animation cannot be produced without changing inputs.

    This is deliberately distinct from environment/setup errors such as a
    missing FFmpeg binary.  Callers may skip this optional output while still
    completing the numerical analysis and report.
    """

    def __init__(
        self,
        stage: str,
        topology: Path,
        trajectory: Path,
        error: BaseException | str,
    ) -> None:
        self.stage = str(stage)
        self.topology = Path(topology).expanduser().resolve()
        self.trajectory = Path(trajectory).expanduser().resolve()
        text = str(error).strip()
        self.error = text or (
            error.__class__.__name__ if isinstance(error, BaseException) else "unknown error"
        )
        super().__init__(
            f"轨迹动画在 {self.stage} 阶段不可用：{self.error}"
        )

    def as_dict(self) -> dict[str, str]:
        return {
            "status": "unavailable",
            "stage": self.stage,
            "topology": str(self.topology),
            "trajectory": str(self.trajectory),
            "error": self.error,
        }


def _animation_output_paths(animation: Mapping[str, Any]) -> tuple[list[Path], str | None]:
    """Return the current animation files, rejecting stale/missing outputs.

    The generator result is the only authority for a current animation.  A
    file left by an earlier execution must never be discovered and promoted by
    the publication adapter.  The summary JSON, MP4 and all current preview
    files are retained as one owned result set.
    """
    raw_values: list[Any] = [
        animation.get("mp4"),
        animation.get("summary_json"),
        animation.get("preview"),
        *(animation.get("preview_files") or ()),
    ]
    outputs: list[Path] = []
    seen: set[Path] = set()
    for raw in raw_values:
        if not raw:
            continue
        try:
            path = Path(str(raw)).expanduser().resolve()
        except (OSError, TypeError, ValueError) as exc:
            return [], f"Animation output path is invalid: {exc}"
        if path in seen:
            continue
        seen.add(path)
        outputs.append(path)
    if not outputs:
        return [], "Animation generator returned no current output files"
    missing = [str(path) for path in outputs if not path.is_file() or path.stat().st_size <= 0]
    if missing:
        return [], "Current animation output is missing or empty: " + ", ".join(missing)
    return outputs, None


def record_animation_outcome(
    standard: dict[str, Any],
    animation: Mapping[str, Any],
    provenance: Any,
) -> dict[str, Any]:
    """Record the generator's current animation result for trusted publication."""
    outcome_id = "trajectory_animation:system"
    outputs, output_error = _animation_output_paths(animation)
    unavailable = str(animation.get("status") or "").casefold() in {
        "unavailable", "failed", "error",
    }
    status = "produced" if not unavailable and output_error is None else "failed"
    reason = output_error or str(animation.get("error") or animation.get("reason") or "")
    outcome = {
        "id": outcome_id,
        "analysis": "trajectory_animation",
        "target": "system",
        "status": status,
        "outputs": [str(path) for path in outputs],
        "reason": reason or None,
        "frame_count": animation.get("trajectory_frames"),
        "rendered_frames": animation.get("rendered_frames"),
        "temporal_semantics": "TIME_SERIES",
    }
    outcomes = [
        item for item in standard.setdefault("analysis_outcomes", [])
        if not (isinstance(item, Mapping) and item.get("id") == outcome_id)
    ]
    outcomes.append(outcome)
    standard["analysis_outcomes"] = outcomes
    provenance_map = standard.setdefault("provenance", {})
    for path in outputs:
        provenance_map[str(path)] = {
            "analysis": "trajectory_animation",
            "validation_kind": "trajectory_animation",
            "outcome_id": outcome_id,
            "status": status,
            "output": str(path),
            "run_id": getattr(provenance, "run_id", None),
            "execution_id": getattr(provenance, "execution_id", None),
            "metric": "qualitative whole-trajectory structural overview",
            "unit": "nm",
            "signature": animation.get("signature"),
            "trajectory_frames": animation.get("trajectory_frames"),
            "sampled_frame_indices": animation.get("sampled_frame_indices"),
            "rendered_frames": animation.get("rendered_frames"),
            "reused_frames": animation.get("reused_frames"),
            "fps": animation.get("fps"),
        }
    return outcome


_TRAJECTORY_READ_ERRORS = (OSError, EOFError, ValueError, RuntimeError, IndexError)


def _read_frame_or_raise(
    universe,
    frame_index: int,
    *,
    stage: str,
    topology: Path,
    trajectory: Path,
) -> None:
    """Read one frame and convert common XDR/reader failures to diagnostics."""
    try:
        universe.trajectory[frame_index]
    except _TRAJECTORY_READ_ERRORS as exc:
        raise AnimationUnavailable(stage, topology, trajectory, exc) from exc


def sample_frame_indices(total_frames: int, max_frames: int) -> list[int]:
    """Uniformly cover the complete trajectory, including both endpoints."""
    total = max(0, int(total_frames))
    limit = max(2, int(max_frames))
    if total <= 0:
        return []
    if total <= limit:
        return list(range(total))
    return sorted({
        round(index * (total - 1) / (limit - 1))
        for index in range(limit)
    })


def _file_identity(path: Path) -> dict[str, object]:
    resolved = Path(path).expanduser().resolve()
    stat = resolved.stat()
    return {
        "path": str(resolved),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def animation_signature(
    topology: Path,
    trajectory: Path,
    *,
    max_frames: int,
    fps: int,
    selection: str,
    max_atoms: int,
) -> tuple[str, dict[str, object]]:
    payload: dict[str, object] = {
        "renderer_version": 2,
        "topology": _file_identity(topology),
        "trajectory": _file_identity(trajectory),
        "max_frames": int(max_frames),
        "fps": int(fps),
        "selection": str(selection),
        "max_atoms": int(max_atoms),
    }
    encoded = json.dumps(
        payload, sort_keys=True, ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest(), payload


def generate_trajectory_animation(
    topology: Path,
    trajectory: Path,
    output_dir: Path,
    **kwargs,
) -> dict[str, Any]:
    """Render with native-safe reader paths while keeping original provenance."""
    import MDAnalysis as mda
    from .reader_paths import native_reader_paths

    topology, trajectory = Path(topology).resolve(), Path(trajectory).resolve()
    if not topology.is_file() or not trajectory.is_file():
        raise FileNotFoundError(f'动画输入不存在：{topology}；{trajectory}')
    with ExitStack() as stack:
        try:
            reader_topology, reader_trajectory = stack.enter_context(native_reader_paths(topology, trajectory))
        except OSError as exc:
            raise AnimationUnavailable('reader-path', topology, trajectory, exc) from exc
        try:
            universe = mda.Universe(str(reader_topology), str(reader_trajectory))
        except _TRAJECTORY_READ_ERRORS as exc:
            raise AnimationUnavailable('open', topology, trajectory, exc) from exc
        try:
            return _render_trajectory_animation(
                topology, trajectory, output_dir, universe=universe, **kwargs,
            )
        finally:
            universe.trajectory.close()


def _render_trajectory_animation(
    topology: Path,
    trajectory: Path,
    output_dir: Path,
    *,
    universe,
    max_frames: int = 180,
    fps: int = 20,
    selection: str = DEFAULT_SELECTION,
    max_atoms: int = 6000,
    progress: Callable[[str, int, int], None] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Render an MP4 spanning the full trajectory and cache each PNG frame.

    Cached frames are keyed by topology/trajectory identity and render settings.
    A stopped run therefore resumes at the first missing frame rather than
    repeating completed rendering work.
    """
    import imageio.v2 as imageio
    import imageio_ffmpeg
    import matplotlib
    import numpy as np
    from PIL import Image

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from .plotting import _publication_style, _save_figure

    _publication_style()

    topology = Path(topology).expanduser().resolve()
    trajectory = Path(trajectory).expanduser().resolve()
    if not topology.is_file() or not trajectory.is_file():
        raise FileNotFoundError(
            f"动画输入不存在：topology={topology}，trajectory={trajectory}"
        )
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    fps = max(1, min(60, int(fps)))
    max_frames = max(2, min(2000, int(max_frames)))
    max_atoms = max(100, min(100_000, int(max_atoms)))

    ffmpeg = Path(imageio_ffmpeg.get_ffmpeg_exe())
    if not ffmpeg.is_file():
        raise RuntimeError(
            "imageio-ffmpeg 已导入但没有可用 FFmpeg；请在分析环境区域执行自动修复。"
        )
    os.environ.setdefault("IMAGEIO_FFMPEG_EXE", str(ffmpeg))

    signature, signature_payload = animation_signature(
        topology,
        trajectory,
        max_frames=max_frames,
        fps=fps,
        selection=selection,
        max_atoms=max_atoms,
    )
    frame_dir = output_dir / f"frames-{signature[:12]}"
    frame_dir.mkdir(parents=True, exist_ok=True)
    metadata_path = frame_dir / "animation_frames.json"

    try:
        atoms = universe.select_atoms(selection)
    except Exception:
        atoms = universe.atoms
    if len(atoms) == 0:
        atoms = universe.atoms
    try:
        heavy = atoms.select_atoms("not name H*")
        if len(heavy):
            atoms = heavy
    except Exception:
        pass
    atom_stride = max(1, (len(atoms) + max_atoms - 1) // max_atoms)
    atoms = atoms[::atom_stride]
    if len(atoms) == 0:
        raise ValueError("轨迹中没有可用于动画的原子。")

    try:
        trajectory_frames = len(universe.trajectory)
    except _TRAJECTORY_READ_ERRORS as exc:
        raise AnimationUnavailable(
            "frame-count", topology, trajectory, exc,
        ) from exc
    frame_indices = sample_frame_indices(trajectory_frames, max_frames)
    if not frame_indices:
        raise ValueError("轨迹不包含可读取的帧。")

    try:
        polymer_indices = set(
            int(index)
            for index in universe.select_atoms("protein or nucleic").indices
        )
    except Exception:
        polymer_indices = set()
    polymer_mask = np.asarray(
        [int(index) in polymer_indices for index in atoms.indices],
        dtype=bool,
    )

    # First pass finds stable axes. This pass is intentionally cheap and makes
    # resumed frame PNGs visually compatible with newly rendered frames.
    extent = 1.0
    for frame_index in frame_indices:
        if cancel_check is not None:
            cancel_check()
        _read_frame_or_raise(
            universe,
            frame_index,
            stage="frame-scan",
            topology=topology,
            trajectory=trajectory,
        )
        positions = np.asarray(atoms.positions, dtype=float)
        centered = positions - positions.mean(axis=0)
        if centered.size:
            extent = max(extent, float(np.nanmax(np.abs(centered))))
    extent *= 1.08

    metadata = {
        "schema_version": 1,
        "signature": signature,
        "inputs": signature_payload,
        "sampled_frame_indices": frame_indices,
        "trajectory_frames": trajectory_frames,
        "selected_atoms": len(atoms),
        "atom_stride": atom_stride,
        "extent_angstrom": extent,
        "figure_contract": {
            "conclusion": (
                "The fitted trajectory remains centred while macromolecular "
                "motion and ligand/cofactor context are shown across the full timespan."
            ),
            "evidence": (
                "Uniformly sampled frames from the first through the last "
                "readable trajectory frame."
            ),
            "archetype": "3D image plate / trajectory overview",
            "limitation": (
                "The animation is a qualitative structural overview, not "
                "quantitative evidence for stability or binding free energy."
            ),
            "exports": "MP4 plus editable SVG, PDF, 600-dpi TIFF and 300-dpi PNG preview",
        },
    }
    metadata_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    rendered = 0
    reused = 0
    total_units = len(frame_indices) * 2

    def draw_frame(positions, time_ns: float):
        fig = plt.figure(figsize=(6.4, 5.44), dpi=100, facecolor="white")
        ax = fig.add_subplot(111, projection="3d")
        if polymer_mask.any():
            cloud = positions[polymer_mask]
            ax.scatter(
                cloud[:, 0], cloud[:, 1], cloud[:, 2],
                s=2.4, c="#0F4D92", alpha=0.72, depthshade=False,
                label="Protein / nucleic acid",
            )
        if (~polymer_mask).any():
            cloud = positions[~polymer_mask]
            ax.scatter(
                cloud[:, 0], cloud[:, 1], cloud[:, 2],
                s=9.0, c="#9A4D8E", alpha=0.92, depthshade=False,
                label="Ligand / cofactor",
            )
        ax.set_xlim(-extent, extent)
        ax.set_ylim(-extent, extent)
        ax.set_zlim(-extent, extent)
        ax.set_box_aspect((1, 1, 1))
        ax.view_init(elev=18, azim=-55)
        ax.set_axis_off()
        ax.set_title(
            f"Whole-trajectory structural overview · {time_ns:.3f} ns",
            fontsize=10,
            pad=8,
        )
        if polymer_mask.any() and (~polymer_mask).any():
            ax.legend(loc="upper right", frameon=False, fontsize=8)
        return fig

    for order, frame_index in enumerate(frame_indices):
        if cancel_check is not None:
            cancel_check()
        frame_path = frame_dir / f"frame_{order:05d}.png"
        valid_cached_frame = False
        if frame_path.is_file() and frame_path.stat().st_size > 0:
            try:
                with Image.open(frame_path) as cached:
                    cached.verify()
                valid_cached_frame = True
            except (OSError, ValueError):
                frame_path.unlink(missing_ok=True)
        if valid_cached_frame:
            reused += 1
            if progress is not None:
                progress(
                    f"复用动画帧 {order + 1}/{len(frame_indices)}",
                    order + 1,
                    total_units,
                )
            continue
        _read_frame_or_raise(
            universe,
            frame_index,
            stage="render",
            topology=topology,
            trajectory=trajectory,
        )
        positions = np.asarray(atoms.positions, dtype=float)
        positions = positions - positions.mean(axis=0)

        time_ns = float(getattr(universe.trajectory.ts, "time", frame_index)) / 1000.0
        fig = draw_frame(positions, time_ns)
        # MP4 encoders require identical pixel dimensions for every frame.
        with matplotlib.rc_context({"savefig.bbox": None}):
            fig.savefig(frame_path, dpi=100, facecolor="white")
        plt.close(fig)
        rendered += 1
        if progress is not None:
            progress(
                f"生成动画帧 {order + 1}/{len(frame_indices)}",
                order + 1,
                total_units,
            )

    mp4 = output_dir / "trajectory_overview.mp4"
    partial = output_dir / "trajectory_overview.partial.mp4"
    summary = output_dir / "trajectory_animation.json"
    reused_mp4 = False
    if mp4.is_file() and mp4.stat().st_size > 0 and summary.is_file():
        try:
            old_summary = json.loads(summary.read_text(encoding="utf-8"))
            reused_mp4 = old_summary.get("signature") == signature
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    if not reused_mp4:
        partial.unlink(missing_ok=True)
        writer = imageio.get_writer(
            str(partial),
            format="FFMPEG",
            mode="I",
            fps=fps,
            codec="libx264",
            quality=7,
            macro_block_size=16,
            ffmpeg_log_level="error",
        )
        try:
            for order in range(len(frame_indices)):
                if cancel_check is not None:
                    cancel_check()
                frame_path = frame_dir / f"frame_{order:05d}.png"
                writer.append_data(imageio.imread(frame_path))
                if progress is not None:
                    progress(
                        f"编码 MP4 {order + 1}/{len(frame_indices)}",
                        len(frame_indices) + order + 1,
                        total_units,
                    )
        finally:
            writer.close()
        os.replace(partial, mp4)
    elif progress is not None:
        progress("复用已完成的 MP4 动画", total_units, total_units)

    # A publication-ready static preview accompanies the screen-resolution MP4.
    _read_frame_or_raise(
        universe,
        frame_indices[0],
        stage="preview",
        topology=topology,
        trajectory=trajectory,
    )
    preview_positions = np.asarray(atoms.positions, dtype=float)
    preview_positions -= preview_positions.mean(axis=0)
    preview_time_ns = (
        float(getattr(universe.trajectory.ts, "time", frame_indices[0])) / 1000.0
    )
    preview_fig = draw_frame(preview_positions, preview_time_ns)
    preview_files = _save_figure(
        preview_fig, output_dir / "trajectory_overview_preview",
    )
    plt.close(preview_fig)
    preview = next(path for path in preview_files if path.suffix.lower() == ".png")

    result = {
        **metadata,
        "mp4": str(mp4),
        "preview": str(preview),
        "preview_files": [str(path) for path in preview_files],
        "frame_cache": str(frame_dir),
        "rendered_frames": rendered,
        "reused_frames": reused,
        "reused_mp4": reused_mp4,
        "fps": fps,
        "duration_seconds": len(frame_indices) / fps,
        "ffmpeg": str(ffmpeg),
    }
    summary.write_text(
        json.dumps(result, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    result["summary_json"] = str(summary)
    return result
