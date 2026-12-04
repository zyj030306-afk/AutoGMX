"""One destination face and tracked widest channels on a pre-aligned trajectory."""

import csv
from dataclasses import dataclass

import numpy as np

from workflow.errors import ValidationError

from .research_spatial import (_geometry_setup, _write_obstacles, geometric_clearance, selected_frames,
                               widest_grid_path)


def route_profile(points):
    length = np.r_[0., np.linalg.norm(np.diff(points, axis=0), axis=1).cumsum()]
    return np.stack([np.interp(np.linspace(0, length[-1], 16), length, column) for column in points.T], axis=1)


@dataclass
class TunnelTrack:
    last_frame: int
    profile: np.ndarray
    observed: int
    first_time: float
    last_time: float
    minimum: float
    maximum: float
    total: float


def assign_track(tracks, frame, time, profile, radius, tolerance, allowed_gap):
    distances = ((float(np.sqrt(np.mean(np.sum((track.profile-profile)**2, axis=1)))), i)
                 for i, track in enumerate(tracks) if frame-track.last_frame <= allowed_gap+1)
    distance, i = min(distances, default=(np.inf, -1))
    if distance > tolerance:
        tracks.append(TunnelTrack(frame, profile, 1, time, time, radius, radius, radius))
        return len(tracks)
    track = tracks[i]
    track.last_frame, track.last_time, track.profile = frame, time, profile
    track.observed += 1
    track.minimum, track.maximum = min(track.minimum, radius), max(track.maximum, radius)
    track.total += radius
    return i+1


def run_tunnel_series(_method, inputs, params, folder, _gmx, command):
    grid, seed, universe, atoms, radii, info = _geometry_setup(inputs, params)
    spacing, probe, face = (params[key] for key in ("grid_spacing_nm", "probe_radius_nm", "exit_face"))
    frames, centerlines, summaries = (folder / name for name in ("tunnel-frames.csv", "tunnel-paths.csv", "tunnel-tracks.csv"))
    tracks = []
    count = open_count = 0
    paths = {"frames": frames, "paths": centerlines, "tracks": summaries}
    with frames.open("w", newline="", encoding="ascii") as frame_file, centerlines.open("w", newline="", encoding="ascii") as path_file:
        frame_writer, path_writer = csv.writer(frame_file), csv.writer(path_file)
        node_fields = ("node", "length_nm", "x_nm", "y_nm", "z_nm", "center_clearance_nm")
        frame_writer.writerow(("frame", "time_ps", "track", "open_for_probe", "bottleneck_lower_bound_nm", "length_nm"))
        path_writer.writerow(("frame", "time_ps", "track", *node_fields))
        for selected, (frame, time, xyz, _) in enumerate(selected_frames(inputs["trajectory"], len(universe.atoms), params)):
            if selected % params["frame_stride"]:
                continue
            command.runner.raise_if_cancelled()
            count += 1
            obstacle_positions = xyz[atoms.indices]
            clearance = geometric_clearance(grid, obstacle_positions, radii)
            route, radius = widest_grid_path(clearance, seed, "xyz".index(face[0]), face[1] == "+", spacing, probe,
                                             command.runner.raise_if_cancelled)
            if not route:
                frame_writer.writerow((frame, time, "", 0, "", ""))
                continue
            points = grid[tuple(np.asarray(route).T)]
            track = assign_track(tracks, count, time, route_profile(points), radius, params["track_rmsd_nm"],
                                 params["max_gap_frames"])
            nodes = [(i, i*spacing, *point, clearance[voxel]) for i, (point, voxel) in enumerate(zip(points, route))]
            frame_writer.writerow((frame, time, track, 1, radius, nodes[-1][1]))
            path_writer.writerows((frame, time, track, *node) for node in nodes)
            if not open_count:
                representative = folder / "representative-centerline.csv"
                with representative.open("w", newline="", encoding="ascii") as output:
                    writer = csv.writer(output)
                    writer.writerow(node_fields)
                    writer.writerows(nodes)
                paths.update(centerline=representative, obstacles=_write_obstacles(folder / "reference-obstacles.csv",
                                                                                  atoms.indices, obstacle_positions, radii))
                info.update(representative_frame=frame, representative_time_ps=time)
            open_count += 1
    if not count:
        raise ValidationError("给定时间范围没有可以追踪的轨迹帧。")
    with summaries.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("track", "first_ps", "last_ps", "observed_frames", "fraction_of_sampled_frames",
                         "min_bottleneck_nm", "mean_bottleneck_nm", "max_bottleneck_nm"))
        writer.writerows((i, track.first_time, track.last_time, track.observed, track.observed/count, track.minimum,
                          track.total/track.observed, track.maximum) for i, track in enumerate(tracks, 1))
    return paths, {**info, "quantity": "tracked_widest_grid_tunnel_to_one_face", "exit_face": face,
        "probe_radius_nm": probe, "frames": count, "open_frames": open_count, "open_fraction": open_count/count,
        "tracks": len(tracks), "frame_stride": params["frame_stride"]}
