"""Periodic-boundary correction and fitting."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Mapping

from workflow.runner import CommandRunner


MULTIMER_PBC_PIPELINE = (
    "whole -> cluster(Multimer_Aggregate) -> mol-center -> rot+trans fit"
)


def preprocess_trajectory(
    gmx: str,
    tpr: Path,
    xtc: Path,
    index: Path,
    output_dir: Path,
    groups: Mapping[str, int],
    runner: CommandRunner,
    *,
    frame_stride: int = 1,
    start_ps: float | None = None,
    end_ps: float | None = None,
    generate_complex_only: bool = False,
    nojump_enabled: bool = True,
    multimer_mode: bool = False,
    aggregate_group: str = "Multimer_Aggregate",
) -> dict[str, Path]:
    """Restrict/sparsify once, correct PBC, then fit the trajectory.

    GROMACS 2024/2025 rejects ``-pbc nojump`` together with
    ``-fit rot+trans`` because rotational fitting must happen *after* PBC
    treatment.  Keeping these as separate commands is also scientifically
    correct.  Monomers use center -> nojump -> fit.  Multimers instead use the
    shared whole -> aggregate cluster -> aggregate center -> fit pipeline and
    never silently fall back to monomer processing.

    Time filtering and ``-skip`` belong only to the first command.  Every later
    coordinate analysis therefore reuses the same bounded trajectory instead
    of rescanning frames outside the user's selected interval.
    """
    if type(multimer_mode) is not bool:
        raise ValueError("多聚体分析选项必须是布尔值。")
    aggregate_id = groups.get(aggregate_group)
    if multimer_mode and aggregate_id is None:
        raise ValueError(f"多聚体分析需要非空的 {aggregate_group} 聚合索引组。")
    if multimer_mode and groups.get("Backbone") is None:
        raise ValueError("多聚体分析需要非空的 Backbone 拟合索引组。")
    start = None if start_ps is None else float(start_ps)
    end = None if end_ps is None else float(end_ps)
    if start is not None and start < 0:
        raise ValueError("Analysis start time must be non-negative")
    if end is not None and end < 0:
        raise ValueError("Analysis end time must be non-negative")
    if start is not None and end is not None and start >= end:
        raise ValueError(
            f"Analysis start time ({start:g} ps) must be earlier than "
            f"end time ({end:g} ps)"
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    centered = output_dir / "md_center.xtc"
    nojump = output_dir / "md_nojump.xtc"
    fitted = output_dir / "md_fit.xtc"
    stride = max(1, int(frame_stride))
    if multimer_mode:
        whole = output_dir / "md_whole.xtc"
        clustered = output_dir / "md_cluster.xtc"
        initial_command = [
            gmx, "trjconv", "-s", str(tpr), "-f", str(xtc), "-n", str(index),
            "-o", str(whole), "-pbc", "whole",
        ]
    else:
        initial_command = [
            gmx, "trjconv", "-s", str(tpr), "-f", str(xtc), "-n", str(index),
            "-o", str(centered), "-pbc", "mol", "-center", "-ur", "compact",
        ]
    if start is not None and start > 0:
        initial_command.extend(["-b", f"{start:g}"])
    if end is not None:
        initial_command.extend(["-e", f"{end:g}"])
    if stride > 1:
        # GROMACS officially supports -skip for writing every Nth frame.  Apply
        # it once at the start so every later analysis reuses the same uniformly
        # sampled, PBC-corrected trajectory.
        initial_command.extend(["-skip", str(stride)])
    runner.run(
        initial_command,
        cwd=output_dir,
        stdin=(
            f"{groups['System']}\n"
            if multimer_mode
            else f"{groups['Complex']}\n{groups['System']}\n"
        ),
        required_inputs=[tpr, xtc, index],
        expected_outputs=[whole if multimer_mode else centered],
    )
    fit_input = centered
    if multimer_mode:
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(whole),
                "-n", str(index), "-o", str(clustered), "-pbc", "cluster",
            ],
            cwd=output_dir,
            stdin=f"{aggregate_id}\n{groups['System']}\n",
            required_inputs=[tpr, whole, index], expected_outputs=[clustered],
        )
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(clustered),
                "-n", str(index), "-o", str(centered), "-pbc", "mol",
                "-center", "-ur", "compact",
            ],
            cwd=output_dir,
            stdin=f"{aggregate_id}\n{groups['System']}\n",
            required_inputs=[tpr, clustered, index], expected_outputs=[centered],
        )
        fit_input = centered
    elif nojump_enabled:
        runner.run(
            [gmx, "trjconv", "-s", str(tpr), "-f", str(centered), "-n", str(index),
             "-o", str(nojump), "-pbc", "nojump"],
            cwd=output_dir, stdin=f"{groups['System']}\n",
            required_inputs=[tpr, centered, index], expected_outputs=[nojump],
        )
        fit_input = nojump
    fit_group = (
        groups["Backbone"]
        if groups.get("Backbone") is not None
        else groups["Solute"]
    )
    runner.run(
        [gmx, "trjconv", "-s", str(tpr), "-f", str(fit_input), "-n", str(index),
         "-o", str(fitted), "-fit", "rot+trans"],
        cwd=output_dir, stdin=f"{fit_group}\n{groups['System']}\n",
        required_inputs=[tpr, fit_input, index], expected_outputs=[fitted],
    )
    # Some classic analysis tools (notably rmsf and mdmat) do not expose a
    # switch that disables topology-based molecule reconstruction.  Give those
    # tools a PBC-neutral structure taken from the already corrected trajectory
    # instead of the original TPR whose molecule layout triggered mshift.cpp.
    reference = output_dir / "analysis_reference.gro"
    runner.run(
        [
            gmx, "trjconv", "-s", str(tpr), "-f", str(fitted),
            "-n", str(index), "-o", str(reference), "-dump",
            f"{max(0.0, start or 0.0):g}",
        ],
        cwd=output_dir, stdin=f"{groups['System']}\n",
        required_inputs=[tpr, fitted, index], expected_outputs=[reference],
    )
    result = {
        "centered": centered,
        "fitted": fitted,
        "reference": reference,
    }
    if multimer_mode:
        result["whole"] = whole
        result["clustered"] = clustered
    elif nojump_enabled:
        result["nojump"] = nojump
    if generate_complex_only:
        complex_only = output_dir / "complex_fit.xtc"
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(fitted),
                "-n", str(index), "-o", str(complex_only),
            ],
            cwd=output_dir, stdin=f"{groups['Complex']}\n",
            required_inputs=[tpr, fitted, index], expected_outputs=[complex_only],
        )
        result["complex"] = complex_only
    return result


def prepare_heavy_analysis_trajectory(
    gmx: str,
    tpr: Path,
    fitted: Path,
    index: Path,
    output_dir: Path,
    groups: Mapping[str, int],
    runner: CommandRunner,
    *,
    estimated_frames: int | None,
    max_frames: int = 1000,
) -> dict[str, object]:
    """Create one shared uniformly sampled trajectory for heavy analyses.

    PCA, clustering, DCCM and residue matrices all cover the complete selected
    time window but do not each rescan thousands of nearly adjacent frames.
    A limit of zero keeps every preprocessed frame for the explicit full-frame
    precision profile.
    """
    total = None if estimated_frames is None else max(0, int(estimated_frames))
    limit = max(0, int(max_frames))
    if limit == 0 or total is None or total <= limit:
        return {
            "trajectory": fitted,
            "frame_stride": 1,
            "estimated_input_frames": total,
            "estimated_output_frames": total,
            "max_frames": limit,
            "shared": False,
        }
    stride = max(1, math.ceil(total / limit))
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / "heavy_uniform.xtc"
    runner.run(
        [
            gmx, "trjconv", "-s", str(tpr), "-f", str(fitted),
            "-n", str(index), "-o", str(output), "-skip", str(stride),
        ],
        cwd=output_dir, stdin=f"{groups['System']}\n",
        required_inputs=[tpr, fitted, index], expected_outputs=[output],
    )
    return {
        "trajectory": output,
        "frame_stride": stride,
        "estimated_input_frames": total,
        "estimated_output_frames": math.ceil(total / stride),
        "max_frames": limit,
        "shared": True,
    }


def prepare_full_viewer_trajectory(
    gmx: str,
    tpr: Path,
    trajectory: Path,
    index: Path,
    output_dir: Path,
    groups: Mapping[str, int | None],
    runner: CommandRunner,
    *,
    multimer_mode: bool = False,
    aggregate_group: str = "Multimer_Aggregate",
) -> dict[str, Path]:
    """Prepare a PBC-corrected, fitted, full-frame trajectory for VMD.

    This path is deliberately independent of analysis sampling.  It never adds
    ``-skip`` or ``-dt`` and therefore preserves every frame stored in the input
    trajectory.  PBC nojump and rotational fitting remain separate GROMACS
    commands for GROMACS 2024+ compatibility.
    """
    if type(multimer_mode) is not bool:
        raise ValueError("多聚体显示选项必须是布尔值。")
    system_group = groups.get("System")
    complex_group = groups.get("Complex")
    multimer_group = groups.get(aggregate_group)
    center_group = multimer_group if multimer_mode else complex_group
    if center_group is None and not multimer_mode:
        center_group = groups.get("Solute")
    fit_group = groups.get("Backbone")
    if fit_group is None:
        fit_group = groups.get("Receptor")
    if fit_group is None:
        fit_group = groups.get("Solute")
    if multimer_mode and multimer_group is None:
        raise ValueError(f"多聚体显示需要非空的 {aggregate_group} 聚合索引组。")
    if system_group is None or center_group is None or fit_group is None:
        raise ValueError(
            "完整轨迹查看需要非空的 System、居中和拟合索引组。"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    intermediate = output_dir / "intermediate"
    intermediate.mkdir(parents=True, exist_ok=True)
    centered = intermediate / "viewer_center.xtc"
    fitted = output_dir / "viewer_full.xtc"
    structure = output_dir / "viewer_structure.gro"

    if multimer_mode:
        whole = intermediate / "viewer_whole.xtc"
        clustered = intermediate / "viewer_cluster.xtc"
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(trajectory),
                "-n", str(index), "-o", str(whole), "-pbc", "whole",
            ],
            cwd=output_dir,
            stdin=f"{system_group}\n",
            required_inputs=[tpr, trajectory, index],
            expected_outputs=[whole],
        )
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(whole),
                "-n", str(index), "-o", str(clustered), "-pbc", "cluster",
            ],
            cwd=output_dir,
            stdin=f"{multimer_group}\n{system_group}\n",
            required_inputs=[tpr, whole, index],
            expected_outputs=[clustered],
        )
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(clustered),
                "-n", str(index), "-o", str(centered), "-pbc", "mol",
                "-center", "-ur", "compact",
            ],
            cwd=output_dir,
            stdin=f"{center_group}\n{system_group}\n",
            required_inputs=[tpr, clustered, index],
            expected_outputs=[centered],
        )
        fit_input = centered
    else:
        nojump = intermediate / "viewer_nojump.xtc"
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(trajectory),
                "-n", str(index), "-o", str(centered), "-pbc", "mol",
                "-center", "-ur", "compact",
            ],
            cwd=output_dir,
            stdin=f"{center_group}\n{system_group}\n",
            required_inputs=[tpr, trajectory, index],
            expected_outputs=[centered],
        )
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(centered),
                "-n", str(index), "-o", str(nojump), "-pbc", "nojump",
            ],
            cwd=output_dir,
            stdin=f"{system_group}\n",
            required_inputs=[tpr, centered, index],
            expected_outputs=[nojump],
        )
        fit_input = nojump
    runner.run(
        [
            gmx, "trjconv", "-s", str(tpr), "-f", str(fit_input),
            "-n", str(index), "-o", str(fitted), "-fit", "rot+trans",
        ],
        cwd=output_dir,
        stdin=f"{fit_group}\n{system_group}\n",
        required_inputs=[tpr, fit_input, index],
        expected_outputs=[fitted],
    )
    runner.run(
        [
            gmx, "trjconv", "-s", str(tpr), "-f", str(fitted),
            "-n", str(index), "-o", str(structure), "-dump", "0",
        ],
        cwd=output_dir,
        stdin=f"{system_group}\n",
        required_inputs=[tpr, fitted, index],
        expected_outputs=[structure],
    )
    outputs = {
        "centered": centered,
        "fitted": fitted,
        "structure": structure,
        "index": index,
    }
    if multimer_mode:
        outputs["whole"] = whole
        outputs["clustered"] = clustered
    else:
        outputs["nojump"] = nojump
    return outputs
