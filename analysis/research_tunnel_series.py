"""Track the widest channel to each selected exit on a pre-aligned trajectory."""

import csv
from collections import Counter
from dataclasses import dataclass

import numpy as np

from workflow.errors import ValidationError

from .research_spatial import (_geometry_setup, _write_obstacles, geometric_clearance, selected_frames,
                               widest_grid_paths)


EXIT_FACES = ("x-", "x+", "y-", "y+", "z-", "z+")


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
    spacing, probe, face = (params[key] for key in ("grid_spacing_nm", "probe_radius_nm", "exit_face"))
    faces = [face, *params["extra_exit_faces"]]
    if (len(faces) > 6 or any(not isinstance(value, str) or value not in EXIT_FACES for value in faces)
            or len(set(faces)) != len(faces)):
        raise ValidationError("主出口和附加出口必须是不重复的 x-、x+、y-、y+、z- 或 z+。")
    grid, seed, universe, atoms, radii, info = _geometry_setup(inputs, params)
    frames, centerlines, summaries, exits = (folder / name for name in (
        "tunnel-frames.csv", "tunnel-paths.csv", "tunnel-tracks.csv", "tunnel-exits.csv"))
    tracks = {outlet: [] for outlet in faces}
    by_exit = Counter()
    representatives = {}
    count = open_count = 0
    paths = {"frames": frames, "paths": centerlines, "tracks": summaries, "exits": exits}
    with frames.open("w", newline="", encoding="ascii") as frame_file, centerlines.open("w", newline="", encoding="ascii") as path_file:
        frame_writer, path_writer = csv.writer(frame_file), csv.writer(path_file)
        node_fields = ("node", "length_nm", "x_nm", "y_nm", "z_nm", "center_clearance_nm")
        frame_writer.writerow(("frame", "time_ps", "track", "open_for_probe", "bottleneck_lower_bound_nm", "length_nm", "exit_face"))
        path_writer.writerow(("frame", "time_ps", "track", *node_fields, "exit_face"))
        for selected, (frame, time, xyz, _) in enumerate(selected_frames(inputs["trajectory"], len(universe.atoms), params)):
            if selected % params["frame_stride"]:
                continue
            command.runner.raise_if_cancelled()
            count += 1
            obstacle_positions = xyz[atoms.indices]
            clearance = geometric_clearance(grid, obstacle_positions, radii)
            routes = widest_grid_paths(clearance, seed, faces, spacing, probe, command.runner.raise_if_cancelled)
            open_count += bool(routes)
            representative_obstacles = None
            for outlet in faces:
                if outlet not in routes:
                    frame_writer.writerow((frame, time, "", 0, "", "", outlet))
                    continue
                route, radius = routes[outlet]
                points = grid[tuple(np.asarray(route).T)]
                track = assign_track(tracks[outlet], count, time, route_profile(points), radius,
                                     params["track_rmsd_nm"], params["max_gap_frames"])
                nodes = [(i, i*spacing, *point, clearance[q]) for i, (point, q) in enumerate(zip(points, route))]
                frame_writer.writerow((frame, time, track, 1, radius, nodes[-1][1], outlet))
                path_writer.writerows((frame, time, track, *node, outlet) for node in nodes)
                by_exit[outlet] += 1
                if outlet in representatives:
                    continue
                if representative_obstacles is None:
                    representative_obstacles = _write_obstacles(folder / f"obstacles-frame-{frame}.csv",
                                                                 atoms.indices, obstacle_positions, radii)
                representative = folder / f"representative-{outlet}.csv"
                with representative.open("w", newline="", encoding="ascii") as output:
                    writer = csv.writer(output)
                    writer.writerow(node_fields)
                    writer.writerows(nodes)
                if not representatives:
                    paths.update(centerline=representative, obstacles=representative_obstacles)
                    info.update(representative_frame=frame, representative_time_ps=time, representative_exit_face=outlet)
                representatives[outlet] = {"frame": frame, "time_ps": time}
                paths[f"centerline/{outlet}"] = representative
                paths[f"obstacles/{outlet}"] = representative_obstacles
    if not count:
        raise ValidationError("给定时间范围没有可以追踪的轨迹帧。")
    with summaries.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("track", "first_ps", "last_ps", "observed_frames", "fraction_of_sampled_frames",
                         "min_bottleneck_nm", "mean_bottleneck_nm", "max_bottleneck_nm", "exit_face"))
        writer.writerows((i, track.first_time, track.last_time, track.observed, track.observed/count, track.minimum,
                          track.total/track.observed, track.maximum, outlet)
                         for outlet, selected_tracks in tracks.items() for i, track in enumerate(selected_tracks, 1))
    with exits.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("exit_face", "sampled_frames", "open_frames", "open_fraction", "tracks"))
        writer.writerows((outlet, count, by_exit[outlet], by_exit[outlet]/count, len(tracks[outlet])) for outlet in faces)
    quantity = "tracked_widest_grid_tunnel_to_one_face" if len(faces) == 1 else "tracked_widest_grid_tunnels_by_exit"
    return paths, {**info, "quantity": quantity, "exit_face": face, "exit_faces": faces,
        "probe_radius_nm": probe, "frames": count, "open_frames": open_count, "open_fraction": open_count/count,
        "representative_by_exit": representatives, "tracks": sum(map(len, tracks.values())), "frame_stride": params["frame_stride"]}
