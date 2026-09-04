"""Conservative discovery of independently analyzable GROMACS datasets."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from analysis.input_datasets import (
    DatasetStatus,
    discover_analysis_datasets,
    unique_output_slugs,
)


def _write(directory: Path, *names: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        (directory / name).write_bytes(b"x")


def test_same_directory_prefixes_form_two_ready_datasets(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "md.tpr", "md.xtc", "md.edr", "md.gro",
        "benchmark.tpr", "benchmark.xtc", "benchmark.edr",
    )

    found = discover_analysis_datasets([tmp_path])

    ready = [item for item in found.datasets if item.selectable]
    assert [item.prefix for item in ready] == ["benchmark", "md"]
    assert ready[0].inputs.energy == (tmp_path / "benchmark.edr").resolve()
    assert ready[0].inputs.coordinates is None
    assert ready[1].inputs.coordinates == (tmp_path / "md.gro").resolve()
    assert found.ready_count == 2
    assert found.blocked_count == 0


def test_folder_scan_never_cross_pairs_directories(tmp_path: Path) -> None:
    left = tmp_path / "left"
    right = tmp_path / "right"
    _write(left, "md.tpr")
    _write(right, "md.xtc")

    found = discover_analysis_datasets([tmp_path])

    assert not any(item.selectable for item in found.datasets)
    assert {item.status for item in found.datasets} == {DatasetStatus.INCOMPLETE}
    assert {item.directory for item in found.datasets} == {
        left.resolve(), right.resolve(),
    }


def test_ambiguous_files_are_visible_but_not_selectable(tmp_path: Path) -> None:
    _write(tmp_path, "a.tpr", "b.tpr", "traj.xtc")

    found = discover_analysis_datasets([tmp_path])

    assert len(found.datasets) == 1
    assert found.datasets[0].status is DatasetStatus.AMBIGUOUS
    assert found.datasets[0].selectable is False
    assert ".tpr" in " ".join(found.datasets[0].reasons)


def test_unmatched_leftover_required_pair_has_an_explanatory_reason(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "a.tpr", "a.xtc", "b.tpr", "c.xtc")

    found = discover_analysis_datasets([tmp_path])

    blocked = [item for item in found.datasets if not item.selectable]
    assert len(blocked) == 1
    assert "文件名前缀不匹配，无法唯一配对" in " ".join(blocked[0].reasons)
    assert all(item.reasons for item in found.datasets if not item.selectable)


def test_same_names_in_two_directories_have_distinct_ids_and_slugs(
    tmp_path: Path,
) -> None:
    for directory_name in ("replica_1", "replica_2"):
        _write(tmp_path / directory_name, "md.tpr", "md.xtc")

    found = discover_analysis_datasets([tmp_path])

    ready = [item for item in found.datasets if item.selectable]
    assert len({item.dataset_id for item in ready}) == 2
    assert len({item.output_slug for item in ready}) == 2
    assert all(item.output_slug.startswith("md-") for item in ready)


def test_depth_five_files_are_excluded(tmp_path: Path) -> None:
    depth_four = tmp_path / "a" / "b" / "c" / "d"
    depth_five = depth_four / "e"
    _write(depth_four, "visible.tpr", "visible.xtc")
    _write(depth_five, "hidden.tpr", "hidden.xtc")

    found = discover_analysis_datasets([tmp_path], max_depth=4)

    assert [item.prefix for item in found.datasets if item.selectable] == ["visible"]
    assert all(item.directory != depth_five.resolve() for item in found.datasets)


def test_directory_symlink_is_skipped_without_following_it(tmp_path: Path) -> None:
    target = tmp_path / "outside"
    selected = tmp_path / "selected"
    _write(target, "hidden.tpr", "hidden.xtc")
    selected.mkdir()
    link = selected / "linked"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation is unavailable: {exc}")

    found = discover_analysis_datasets([selected])

    assert found.datasets == ()
    assert found.scan_summary["skipped_symlinks"] == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows junction behavior")
def test_windows_junction_root_and_entry_are_skipped(tmp_path: Path) -> None:
    if not hasattr(Path, "is_junction"):
        pytest.skip("Path.is_junction is unavailable")
    target = tmp_path / "target"
    selected = tmp_path / "selected"
    _write(target, "hidden.tpr", "hidden.xtc")
    selected.mkdir()
    root_junction = tmp_path / "root-junction"
    entry_junction = selected / "entry-junction"
    for junction in (root_junction, entry_junction):
        completed = subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(target)],
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            pytest.skip("junction creation is unavailable: " + completed.stderr.strip())

    root_found = discover_analysis_datasets([root_junction])
    entry_found = discover_analysis_datasets([selected])

    assert root_found.datasets == ()
    assert root_found.scan_summary["skipped_symlinks"] == 1
    assert entry_found.datasets == ()
    assert entry_found.scan_summary["skipped_symlinks"] == 1


def test_explicit_files_form_one_manual_group_even_across_directories(
    tmp_path: Path,
) -> None:
    topology_dir = tmp_path / "topology"
    trajectory_dir = tmp_path / "trajectory"
    optional_dir = tmp_path / "optional"
    _write(topology_dir, "system.tpr")
    _write(trajectory_dir, "production.xtc")
    _write(optional_dir, "structure.pdb", "energy.edr", "custom.ndx")
    selected = [
        topology_dir / "system.tpr",
        trajectory_dir / "production.xtc",
        optional_dir / "structure.pdb",
        optional_dir / "energy.edr",
        optional_dir / "custom.ndx",
    ]

    found = discover_analysis_datasets(selected)

    assert len(found.datasets) == 1
    dataset = found.datasets[0]
    assert dataset.selectable
    assert dataset.prefix == "manual"
    assert dataset.inputs.topology == selected[0].resolve()
    assert dataset.inputs.trajectory == selected[1].resolve()
    assert dataset.inputs.coordinates == selected[2].resolve()
    assert dataset.inputs.energy == selected[3].resolve()
    assert dataset.inputs.index == selected[4].resolve()


def test_unique_required_pair_may_have_different_stems(tmp_path: Path) -> None:
    _write(tmp_path, "system.tpr", "production.xtc", "only.gro")

    found = discover_analysis_datasets([tmp_path])

    assert len(found.datasets) == 1
    dataset = found.datasets[0]
    assert dataset.selectable
    assert dataset.inputs.topology.name == "system.tpr"
    assert dataset.inputs.trajectory.name == "production.xtc"
    assert dataset.inputs.coordinates.name == "only.gro"


def test_orphan_optional_file_is_not_attached_to_one_of_multiple_pairs(
    tmp_path: Path,
) -> None:
    _write(
        tmp_path,
        "a.tpr", "a.xtc", "b.tpr", "b.xtc", "unrelated.gro",
    )

    found = discover_analysis_datasets([tmp_path])

    ready = [item for item in found.datasets if item.selectable]
    assert [item.prefix for item in ready] == ["a", "b"]
    assert all(item.inputs.coordinates is None for item in ready)
    assert all(
        (tmp_path / "unrelated.gro").resolve()
        not in item.inputs.candidates.get("坐标", [])
        for item in ready
    )


def test_dataset_order_and_identifiers_are_deterministic(tmp_path: Path) -> None:
    _write(tmp_path / "zeta", "md.tpr", "md.xtc")
    _write(tmp_path / "alpha", "run.tpr", "run.xtc")

    first = discover_analysis_datasets([tmp_path])
    second = discover_analysis_datasets([tmp_path])

    assert [item.relative_directory for item in first.datasets] == ["alpha", "zeta"]
    assert [item.dataset_id for item in first.datasets] == [
        item.dataset_id for item in second.datasets
    ]
    assert [item.output_slug for item in first.datasets] == [
        item.output_slug for item in second.datasets
    ]


def test_unique_output_slugs_sanitizes_names_and_only_suffixes_collisions(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "one", "safe.tpr", "safe.xtc")
    _write(tmp_path / "two", "safe.tpr", "safe.xtc")
    _write(tmp_path / "three", "别名.tpr", "别名.xtc")
    found = discover_analysis_datasets([tmp_path])

    slugs = unique_output_slugs(found.datasets)

    assert set(slugs) == {item.dataset_id for item in found.datasets}
    assert len({value.casefold() for value in slugs.values()}) == 3
    assert all(set(value) <= set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-"
    ) for value in slugs.values())
    chinese = next(item for item in found.datasets if item.prefix == "别名")
    assert slugs[chinese.dataset_id] == "dataset"


def test_output_slug_avoids_windows_device_names_and_unsafe_length(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "reserved", "CON.tpr", "CON.xtc")
    long_name = "x" * 140
    _write(tmp_path / "long", f"{long_name}.tpr", f"{long_name}.xtc")

    found = discover_analysis_datasets([tmp_path])
    slugs = unique_output_slugs(found.datasets)

    reserved = next(item for item in found.datasets if item.prefix == "CON")
    long_dataset = next(item for item in found.datasets if item.prefix == long_name)
    assert slugs[reserved.dataset_id].split(".", 1)[0].upper() != "CON"
    assert len(slugs[reserved.dataset_id]) <= 96
    assert len(slugs[long_dataset.dataset_id]) <= 96


def test_scan_warnings_are_carried_by_ready_inputs(tmp_path: Path) -> None:
    selected = tmp_path / "selected"
    target = tmp_path / "target"
    _write(selected, "md.tpr", "md.xtc")
    _write(target, "ignored.edr")
    link = selected / "linked"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation is unavailable: {exc}")

    dataset = discover_analysis_datasets([selected]).datasets[0]

    assert any("链接" in warning for warning in dataset.inputs.warnings)
    assert dataset.inputs.scan_summary["skipped_symlinks"] == 1
