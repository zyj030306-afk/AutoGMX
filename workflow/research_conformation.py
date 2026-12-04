"""Extract one audited, full-system frame for structure and target inputs."""

import math
import re

from .errors import ValidationError


def extract_trajectory_gro(gmx, command, target, tpr, trajectory, *, time_ps=None, frame_number=None, tolerance_ps=1e-3):
    from .research_plumed import _structure_atoms

    args = [gmx, "trjconv", "-s", str(tpr), "-f", str(trajectory), "-o", target.name, "-novel"]
    required = [tpr, trajectory]
    stdin = "0\n"
    if frame_number is not None:
        index = target.with_suffix(".ndx")
        index.write_text(f"[ SelectedFrame ]\n{frame_number}\n", encoding="ascii")
        required.append(index)
        args.extend(["-fr", index.name])
        stdin += "0\n"
    else:
        args.extend(["-dump", str(time_ps)])
    command(args, cwd=target.parent, stdin=stdin, required_inputs=required, expected_outputs=[target])
    title = target.read_text(encoding="utf-8", errors="replace").splitlines()[0]
    actual = re.search(r"\bt=\s*([-+\d.eE]+)", title)
    if actual is None or not math.isfinite(float(actual[1])):
        raise ValidationError("GROMACS 输出缺少可核对的帧时间。")
    time = float(actual[1])
    if time_ps is not None and abs(time-time_ps) > tolerance_ps:
        raise ValidationError(f"最近的轨迹帧为 {time:g} ps，超出请求时间 {time_ps:g} ps 的容差。")
    return time, _structure_atoms(target)


def run_trajectory_frame(_method, inputs, params, folder, gmx, command):
    if not params["mapping_reviewed"]:
        raise ValidationError("请核对 TPR 与轨迹原子顺序和完整性。")
    target = folder / "structure.gro"
    time_mode = params["selection"] == "time"
    frame = None if time_mode else params["frame_number"]
    requested = params["time_ps"] if time_mode else None
    time, atoms = extract_trajectory_gro(gmx, command, target, inputs["tpr"], inputs["trajectory"],
                                       time_ps=requested, frame_number=frame, tolerance_ps=params["tolerance_ps"])
    return {"structure": target}, {"time_ps": time, "frame_number": frame, "requested_time_ps": requested,
                                   "atom_count": len(atoms), "selection": params["selection"]}
