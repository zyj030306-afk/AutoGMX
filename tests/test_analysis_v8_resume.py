from __future__ import annotations

from analysis.capabilities import scientific_backend_fingerprint
from analysis.pipeline import _planned_analysis_definition


def _capabilities(version: str, *, modern: bool) -> dict[str, object]:
    backend = {
        "gromacs_version": version,
        "version_command_ok": True,
        "help_commands": {
            "hbond": True, "hbond-legacy": True, "gyrate": True,
            "dssp": True, "do_dssp": True, "covar": True, "anaeig": True,
        },
        "features": {
            "gromacs_version": version,
            "hbond_backend": "modern-selection" if modern else "legacy-gmx-hbond",
            "hbond_geometry": {
                "distance_cutoff_nm": 0.35,
                "angle_cutoff_degrees": 30.0,
                "donor_elements": ["N", "O"],
                "acceptor_elements": ["N", "O"],
                "resolved": True,
            },
            "gyrate_backend": "modern" if modern else "legacy-gyrate",
            "dssp_command": modern,
            "do_dssp_command": not modern,
            "pca_fit_flag": ["-nofit"],
            "covar_boolean_options": {
                "fit": {"toggle_supported": True, "default": True},
                "pbc": {"toggle_supported": True, "default": True},
            },
            "pbc_disable_flags": {"covar": "-nopbc" if not modern else "-normpbc"},
            "anaeig_boolean_options": {"fit": {"toggle_supported": False}},
        },
    }
    return backend


def test_gromacs_version_backend_change_changes_scientific_fingerprint() -> None:
    old = scientific_backend_fingerprint(_capabilities("2020.3", modern=False))
    new = scientific_backend_fingerprint(_capabilities("2026.2", modern=True))

    assert old["resolved"] is True
    assert new["resolved"] is True
    assert old["fingerprint_digest"] != new["fingerprint_digest"]
    assert old["gromacs_version_family"] != new["gromacs_version_family"]
    assert old["hbond_backend"] == "legacy-gmx-hbond"
    assert new["hbond_backend"] == "modern-selection"


def test_scientific_fingerprint_excludes_resource_and_location_fields() -> None:
    first = _capabilities("2026.2", modern=True)
    second = _capabilities("2026.2", modern=True)
    first.update({"hostname": "node-a", "gpu": "A100", "analysis_cpu_threads": 4})
    second.update({"hostname": "node-b", "gpu": "H100", "analysis_cpu_threads": 16})

    assert scientific_backend_fingerprint(first) == scientific_backend_fingerprint(second)


def test_missing_version_or_backend_semantics_is_unresolved() -> None:
    missing_version = scientific_backend_fingerprint({"features": {}})
    incomplete = scientific_backend_fingerprint({
        "version_command_ok": True,
        "gromacs_version": "2026.2",
        "features": {"gromacs_version": "2026.2"},
    })

    assert missing_version["resolved"] is False
    assert incomplete["resolved"] is False


def test_planned_input_identity_uses_role_and_content_not_absolute_location(
    tmp_path,
) -> None:
    from analysis.pipeline import _input_content_identity

    first_root = tmp_path / "first"
    moved_root = tmp_path / "moved"
    first_root.mkdir()
    moved_root.mkdir()
    first_paths = []
    moved_paths = []
    for name, payload in (
        ("md.tpr", b"same tpr"),
        ("md.xtc", b"same xtc"),
        ("md.edr", b"same edr"),
        ("index.ndx", b"same index"),
    ):
        original = first_root / name
        copied = moved_root / name
        original.write_bytes(payload)
        copied.write_bytes(payload)
        first_paths.append(original)
        moved_paths.append(copied)

    first_identity = _input_content_identity(first_paths)
    moved_identity = _input_content_identity(moved_paths)
    assert first_identity == moved_identity
    assert str(first_root) not in repr(first_identity)


def test_thread_count_is_not_part_of_planned_scientific_identity(tmp_path) -> None:
    paths = []
    for filename, payload in (
        ("md.tpr", b"tpr"), ("md.xtc", b"xtc"),
        ("md.edr", b"edr"), ("index.ndx", b"ndx"),
    ):
        path = tmp_path / filename
        path.write_bytes(payload)
        paths.append(path)
    backend = scientific_backend_fingerprint(_capabilities("2026.2", modern=True))
    common = {
        "tpr": paths[0], "xtc": paths[1], "edr": paths[2], "index": paths[3],
        "groups": {"System": 0, "Backbone": 1},
        "selected_analyses": ["rmsd"], "start_ns": 0.0, "end_ns": None,
        "multimer_mode": False, "backend_fingerprint": backend,
    }
    four_threads, four_digest = _planned_analysis_definition(
        config={"analysis": {"analysis_cpu_threads": 4}}, **common,
    )
    eight_threads, eight_digest = _planned_analysis_definition(
        config={"analysis": {"analysis_cpu_threads": 8}}, **common,
    )

    assert four_digest == eight_digest
    assert four_threads["scientific_options"].get("analysis_cpu_threads") is None
    assert eight_threads["scientific_options"].get("analysis_cpu_threads") is None


def test_pca_overlap_and_command_contract_are_in_the_planned_digest(tmp_path) -> None:
    paths = []
    for filename, payload in (
        ("md.tpr", b"tpr"), ("md.xtc", b"xtc"),
        ("md.edr", b"edr"), ("index.ndx", b"ndx"),
    ):
        path = tmp_path / filename
        path.write_bytes(payload)
        paths.append(path)
    backend = scientific_backend_fingerprint(_capabilities("2026.2", modern=True))
    common = {
        "tpr": paths[0], "xtc": paths[1], "edr": paths[2], "index": paths[3],
        "groups": {"System": 0, "Backbone": 1},
        "selected_analyses": ["pca"], "start_ns": 0.0, "end_ns": None,
        "multimer_mode": False, "backend_fingerprint": backend,
    }
    definition, original_digest = _planned_analysis_definition(
        config={"analysis": {}}, **common,
    )
    assert definition["scientific_options"]["pca_split_half_overlap_method"] == (
        "covar-trr-canonical-subspace-svd-v1"
    )
    assert definition["scientific_options"]["resolved_command_provenance_contract"] == (
        "exact-argv-v1"
    )
    changed = dict(definition)
    changed["scientific_options"] = {
        **definition["scientific_options"],
        "pca_split_half_overlap_method": "quantized-xpm",
    }
    from analysis.provenance import planned_analysis_definition_digest

    assert planned_analysis_definition_digest(changed) != original_digest
