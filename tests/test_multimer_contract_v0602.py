"""Configuration and topology contracts for shared multimer processing."""

from __future__ import annotations

import copy
from dataclasses import FrozenInstanceError
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.multimer import (
    MultimerAtomGroup,
    MultimerTopology,
    inspect_tpr_multimer,
    migrate_multimer_analysis_config,
)
from analysis.standalone import AnalysisInputs, write_augmented_analysis_index
from workflow.config import load_config, validate_config
from workflow.errors import ConfigurationError
from workflow.system_builder import (
    build_project_analysis_atom_groups,
    read_index_atom_groups,
    write_analysis_index,
)


class _FakeAtoms:
    def __init__(
        self,
        indices: tuple[int, ...],
        *,
        backbone_indices: tuple[int, ...] = (),
    ) -> None:
        self.indices = indices
        self._backbone_indices = backbone_indices

    def __len__(self) -> int:
        return len(self.indices)

    def select_atoms(self, selection: str):
        if selection in {"backbone", "name N CA C"}:
            return _FakeAtoms(self._backbone_indices)
        if selection == "protein":
            return self
        raise AssertionError(f"unexpected fake atom selection: {selection}")


def _fake_mdanalysis():
    chain_c = SimpleNamespace(
        segid="Protein_chain_C",
        atoms=_FakeAtoms((0, 1, 2), backbone_indices=(0, 1)),
    )
    chain_d = SimpleNamespace(
        segid="Protein_chain_D",
        atoms=_FakeAtoms((3, 4, 5), backbone_indices=(3, 4)),
    )
    protein = _FakeAtoms((0, 1, 2, 3, 4, 5))
    protein.segments = (chain_c, chain_d)
    protein.chainIDs = ("C", "C", "C", "D", "D", "D")
    residues = (
        SimpleNamespace(
            ix=0,
            resname="ALA",
            resid=1,
            segid="Protein_chain_C",
            atoms=_FakeAtoms((0, 1, 2)),
        ),
        SimpleNamespace(
            ix=1,
            resname="ALA",
            resid=1,
            segid="Protein_chain_D",
            atoms=_FakeAtoms((3, 4, 5)),
        ),
        SimpleNamespace(
            ix=2,
            resname="L01",
            resid=1,
            segid="Ligands",
            atoms=_FakeAtoms((6, 7)),
        ),
        SimpleNamespace(
            ix=3,
            resname="L02",
            resid=2,
            segid="Ligands",
            atoms=_FakeAtoms((8, 9)),
        ),
    )

    class Universe:
        def __init__(self, filename: str, topology_format: str) -> None:
            assert Path(filename).name == "md.tpr"
            assert topology_format == "TPR"
            self.residues = residues

        def select_atoms(self, selection: str):
            assert selection == "protein"
            return protein

    return SimpleNamespace(Universe=Universe)


def _minimal_valid_config() -> dict:
    return {
        "project": {"input_structure": "ignored.pdb"},
        "components": {"selected": ["protein"], "proteins": ["protein"], "ligands": []},
        "environment": {"ph": 7.4, "buffer": {"explicit": False}, "ions": {}},
        "forcefield": {"protein": "amber99sb-ildn", "ligand": "gaff2", "water": "tip3p"},
        "box": {"type": "dodecahedron", "distance_nm": 1.2},
        "simulation": {
            "temperature_K": 310,
            "pressure_bar": 1.0,
            "timestep_fs": 2,
            "nvt_time_ps": "500 ps",
            "npt_time_ps": "1 ns",
            "production_time_ns": "100 ns",
            "constraints": "h-bonds",
            "replicas": 1,
        },
        "analysis": {
            "multimer_mode": False,
            "multimer_detection_source": "unavailable",
            "detected_protein_chain_count": None,
        },
    }


def _write_project_index_fixture(tmp_path: Path) -> tuple[dict[str, list[int]], Path]:
    atoms = [
        (1, "ALA", "N"),
        (1, "ALA", "CA"),
        (1, "ALA", "C"),
        (2, "GLY", "N"),
        (2, "GLY", "CA"),
        (2, "GLY", "C"),
        (3, "L01", "C1"),
        (3, "L01", "O1"),
        (4, "L02", "C1"),
        (4, "L02", "O1"),
        (5, "SOL", "OW"),
        (6, "NA", "NA"),
    ]
    coordinates = tmp_path / "system.gro"
    rows = ["project multimer index", str(len(atoms))]
    rows.extend(
        f"{resid:5d}{resname:<5}{name:>5}{serial:5d}"
        f"{serial / 100:8.3f}{serial / 100:8.3f}{serial / 100:8.3f}"
        for serial, (resid, resname, name) in enumerate(atoms, 1)
    )
    rows.append("  4.00000  4.00000  4.00000")
    coordinates.write_text("\n".join(rows) + "\n", encoding="ascii")
    parsed_atoms = [
        {"name": name, "resname": resname}
        for _resid, resname, name in atoms
    ]
    config = {
        "components": {
            "selected": ["chain_c", "chain_d", "ligand_1", "ligand_2"],
            "proteins": ["chain_c", "chain_d"],
            "ligands": ["ligand_1", "ligand_2"],
            "primary_ligand": "ligand_1",
        },
    }
    metadata = {
        "component_charges": [
            {"component_id": "chain_c", "atom_start": 1, "atom_end": 3},
            {"component_id": "chain_d", "atom_start": 4, "atom_end": 6},
            {"component_id": "ligand_1", "atom_start": 7, "atom_end": 8},
            {"component_id": "ligand_2", "atom_start": 9, "atom_end": 10},
        ],
    }
    extra = build_project_analysis_atom_groups(config, metadata, parsed_atoms)
    index = tmp_path / "index.ndx"
    write_analysis_index(coordinates, index, extra_atom_groups=extra)
    return read_index_atom_groups(index), index


def test_project_index_keeps_complex_primary_only_and_aggregate_all_ligands(
    tmp_path: Path,
) -> None:
    groups, _index = _write_project_index_fixture(tmp_path)

    assert groups["Complex"] == list(range(1, 9))
    assert groups["All_Ligands"] == [7, 8, 9, 10]
    assert groups["Multimer_Aggregate"] == list(range(1, 11))
    assert groups["Protein_Chain_1"] == [1, 2, 3]
    assert groups["Protein_Chain_2"] == [4, 5, 6]
    assert groups["Protein_Chain_1_Backbone"] == [1, 2, 3]
    assert groups["Protein_Chain_2_Backbone"] == [4, 5, 6]
    assert groups["Ligand_Component_1"] == [7, 8]
    assert groups["Ligand_Component_2"] == [9, 10]
    assert not set(groups["Multimer_Aggregate"]) & {11, 12}


@pytest.mark.parametrize(
    ("metadata_rows", "message"),
    (
        (
            [
                {"component_id": "chain_c", "atom_start": 1, "atom_end": 3},
                {"component_id": "chain_d", "atom_start": 4, "atom_end": 6},
                {"component_id": "ligand_1", "atom_start": 7, "atom_end": 8},
            ],
            "ligand_2.*missing",
        ),
        (
            [
                {"component_id": "chain_c", "atom_start": 1, "atom_end": 3},
                {"component_id": "chain_d", "atom_start": 4, "atom_end": 99},
                {"component_id": "ligand_1", "atom_start": 7, "atom_end": 8},
                {"component_id": "ligand_2", "atom_start": 9, "atom_end": 10},
            ],
            "chain_d.*outside",
        ),
    ),
)
def test_project_multimer_rejects_missing_or_out_of_range_selected_component(
    metadata_rows: list[dict[str, object]],
    message: str,
) -> None:
    config = {
        "components": {
            "proteins": ["chain_c", "chain_d"],
            "ligands": ["ligand_1", "ligand_2"],
            "primary_ligand": "ligand_1",
        },
    }
    final_atoms = [{"name": "CA"} for _ in range(12)]

    with pytest.raises(ValueError, match=message):
        build_project_analysis_atom_groups(
            config, {"component_charges": metadata_rows}, final_atoms,
        )


def test_standalone_augments_user_index_without_modifying_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _groups, coordinates_index = _write_project_index_fixture(tmp_path)
    coordinates = tmp_path / "system.gro"
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")
    user_index = tmp_path / "user.ndx"
    user_index.write_text("[ User_Custom ]\n2 4 6\n", encoding="ascii")
    original = user_index.read_bytes()
    original_mtime = user_index.stat().st_mtime_ns
    topology_contract = MultimerTopology(
        (
            MultimerAtomGroup("Protein_Chain_1", "chain C", (1, 2, 3), "protein", "C"),
            MultimerAtomGroup("Protein_Chain_2", "chain D", (4, 5, 6), "protein", "D"),
        ),
        (
            MultimerAtomGroup(
                "Protein_Chain_1_Backbone", "chain C backbone", (1, 2, 3),
                "protein_backbone", "C",
            ),
            MultimerAtomGroup(
                "Protein_Chain_2_Backbone", "chain D backbone", (4, 5, 6),
                "protein_backbone", "D",
            ),
        ),
        (
            MultimerAtomGroup("Ligand_Component_1", "L01 3", (7, 8), "ligand", "L01:3"),
            MultimerAtomGroup("Ligand_Component_2", "L02 4", (9, 10), "ligand", "L02:4"),
        ),
        "tpr-auto",
    )
    monkeypatch.setattr(
        "analysis.standalone.inspect_tpr_multimer",
        lambda *_args, **_kwargs: topology_contract,
    )
    inputs = AnalysisInputs(
        topology=topology,
        coordinates=coordinates,
        index=user_index,
        ligand_resnames=["L01", "L02"],
        primary_ligand_resname="L02",
    )
    output_index = tmp_path / "run" / "index.ndx"

    group_numbers = write_augmented_analysis_index(
        inputs,
        coordinates,
        output_index,
    )

    written = read_index_atom_groups(output_index)
    assert coordinates_index != output_index
    assert group_numbers["User_Custom"] is not None
    assert written["User_Custom"] == [2, 4, 6]
    assert written["Complex"] == [1, 2, 3, 4, 5, 6, 9, 10]
    assert written["Multimer_Aggregate"] == list(range(1, 11))
    assert user_index.read_bytes() == original
    assert user_index.stat().st_mtime_ns == original_mtime


def test_standalone_rejects_primary_ligand_outside_selected_ligands(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _groups, _index = _write_project_index_fixture(tmp_path)
    coordinates = tmp_path / "system.gro"
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")
    monkeypatch.setattr(
        "analysis.standalone.inspect_tpr_multimer",
        lambda *_args, **_kwargs: MultimerTopology((), (), (), "unavailable"),
    )
    inputs = AnalysisInputs(
        topology=topology,
        coordinates=coordinates,
        ligand_resnames=["L01", "L02"],
        primary_ligand_resname="BAD",
    )

    with pytest.raises(ValueError, match="主配体.*BAD.*L01.*L02"):
        write_augmented_analysis_index(inputs, coordinates, tmp_path / "bad.ndx")


def test_standalone_rejects_conflicting_user_multimer_aggregate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _groups, _index = _write_project_index_fixture(tmp_path)
    coordinates = tmp_path / "system.gro"
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")
    user_index = tmp_path / "user.ndx"
    user_index.write_text("[ Multimer_Aggregate ]\n1 2 3 7 8\n", encoding="ascii")
    topology_contract = MultimerTopology(
        (
            MultimerAtomGroup("Protein_Chain_1", "chain C", (1, 2, 3), "protein", "C"),
            MultimerAtomGroup("Protein_Chain_2", "chain D", (4, 5, 6), "protein", "D"),
        ),
        (),
        (MultimerAtomGroup("Ligand_Component_1", "L01", (7, 8), "ligand", "L01"),),
        "tpr-auto",
    )
    monkeypatch.setattr(
        "analysis.standalone.inspect_tpr_multimer",
        lambda *_args, **_kwargs: topology_contract,
    )
    inputs = AnalysisInputs(
        topology=topology,
        coordinates=coordinates,
        index=user_index,
        ligand_resnames=["L01"],
    )

    with pytest.raises(ValueError, match="Multimer_Aggregate.*不一致"):
        write_augmented_analysis_index(inputs, coordinates, tmp_path / "run.ndx")


def test_required_multimer_index_rejects_unavailable_tpr(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _groups, _index = _write_project_index_fixture(tmp_path)
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")
    monkeypatch.setattr(
        "analysis.standalone.inspect_tpr_multimer",
        lambda *_args, **_kwargs: MultimerTopology(
            (), (), (), "unavailable", "unsupported TPR",
        ),
    )
    inputs = AnalysisInputs(
        topology=topology,
        coordinates=tmp_path / "system.gro",
        ligand_resnames=["L01"],
    )

    with pytest.raises(ValueError, match="required.*unsupported TPR"):
        write_augmented_analysis_index(
            inputs,
            tmp_path / "system.gro",
            tmp_path / "run.ndx",
            multimer_required=True,
        )


def test_multimer_required_requires_strict_boolean(tmp_path: Path) -> None:
    _groups, _index = _write_project_index_fixture(tmp_path)
    with pytest.raises(ValueError, match="boolean"):
        write_augmented_analysis_index(
            AnalysisInputs(coordinates=tmp_path / "system.gro"),
            tmp_path / "system.gro",
            tmp_path / "run.ndx",
            multimer_required=1,  # type: ignore[arg-type]
        )


def test_multimer_topology_aggregates_all_chains_and_ligands(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")
    monkeypatch.setitem(sys.modules, "MDAnalysis", _fake_mdanalysis())

    result = inspect_tpr_multimer(topology, ("L01", "L02"))

    assert result.protein_chain_count == 2
    assert result.aggregate_indices == tuple(range(1, 11))
    assert [group.name for group in result.protein_groups] == [
        "Protein_Chain_1",
        "Protein_Chain_2",
    ]
    assert [group.name for group in result.protein_backbone_groups] == [
        "Protein_Chain_1_Backbone",
        "Protein_Chain_2_Backbone",
    ]
    assert [group.name for group in result.ligand_groups] == [
        "Ligand_Component_1",
        "Ligand_Component_2",
    ]
    assert result.source == "tpr-auto"
    assert len(result.aggregate_fingerprint) == 64


def test_repeated_ligand_residues_remain_separate_components(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")
    fake = _fake_mdanalysis()
    original_universe = fake.Universe

    class Universe(original_universe):
        def __init__(self, filename: str, topology_format: str) -> None:
            super().__init__(filename, topology_format)
            self.residues = (
                *self.residues,
                SimpleNamespace(
                    ix=4,
                    resname="L01",
                    resid=3,
                    segid="Ligands",
                    atoms=_FakeAtoms((10, 11)),
                ),
            )

    fake.Universe = Universe
    monkeypatch.setitem(sys.modules, "MDAnalysis", fake)

    result = inspect_tpr_multimer(topology, ("L01",))

    assert [group.atom_indices for group in result.ligand_groups] == [
        (7, 8),
        (11, 12),
    ]
    assert result.ligand_groups[0].component_id != result.ligand_groups[1].component_id


def test_mixed_segment_protein_selection_failure_never_uses_entire_segment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")

    class MixedSegmentAtoms:
        indices = (0, 1, 2, 3)  # protein plus ligand/water in one segment

        def select_atoms(self, selection: str):
            assert selection == "protein"
            raise RuntimeError("selection metadata missing")

    protein = _FakeAtoms((0, 1))
    protein.segments = (
        SimpleNamespace(segid="mixed", atoms=MixedSegmentAtoms()),
    )
    protein.chainIDs = ("A", "A")

    class Universe:
        residues = ()

        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def select_atoms(self, selection: str):
            assert selection == "protein"
            return protein

    monkeypatch.setitem(sys.modules, "MDAnalysis", SimpleNamespace(Universe=Universe))

    result = inspect_tpr_multimer(topology, ("L01",))

    assert result.source == "unavailable"
    assert result.aggregate_indices == ()
    assert result.warning is not None
    assert "Unable to isolate protein atoms" in result.warning


def test_chain_id_fallback_builds_distinct_protein_and_backbone_groups(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")
    protein = _FakeAtoms((0, 1, 2, 3, 4, 5))
    protein.segments = ()
    protein.chainIDs = ("C", "C", "C", "D", "D", "D")
    protein.names = ("N", "CA", "CB", "N", "CA", "CB")

    class Universe:
        residues = ()

        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def select_atoms(self, selection: str):
            assert selection == "protein"
            return protein

    monkeypatch.setitem(sys.modules, "MDAnalysis", SimpleNamespace(Universe=Universe))

    result = inspect_tpr_multimer(topology, ())

    assert [group.atom_indices for group in result.protein_groups] == [
        (1, 2, 3),
        (4, 5, 6),
    ]
    assert [group.atom_indices for group in result.protein_backbone_groups] == [
        (1, 2),
        (4, 5),
    ]


def test_topology_contract_is_immutable_and_fingerprint_tracks_membership() -> None:
    protein = MultimerAtomGroup("Protein_Chain_1", "chain C", (1, 2), "protein", "C")
    ligand = MultimerAtomGroup("Ligand_Component_1", "L01 1", (3,), "ligand", "L01:1")
    first = MultimerTopology((protein,), (), (ligand,), "structure-auto")
    second = MultimerTopology((protein,), (), (), "structure-auto")

    with pytest.raises(FrozenInstanceError):
        first.source = "user"  # type: ignore[misc]
    assert first.aggregate_fingerprint != second.aggregate_fingerprint


def test_aggregate_fingerprint_is_stable_for_the_same_membership_ordering() -> None:
    forward = MultimerTopology(
        (MultimerAtomGroup("Protein_Chain_1", "C", (3, 1, 2), "protein", "C"),),
        (),
        (MultimerAtomGroup("Ligand_Component_1", "L01", (5, 4), "ligand", "L01"),),
        "tpr-auto",
    )
    reordered = MultimerTopology(
        (MultimerAtomGroup("Protein_Chain_1", "C", (1, 2, 3), "protein", "C"),),
        (),
        (MultimerAtomGroup("Ligand_Component_1", "L01", (4, 5), "ligand", "L01"),),
        "tpr-auto",
    )

    assert forward.aggregate_fingerprint == reordered.aggregate_fingerprint


def test_validate_for_multimer_rejects_unsafe_aggregates() -> None:
    empty = MultimerTopology((), (), (), "unavailable")
    ligand_only = MultimerTopology(
        (),
        (),
        (MultimerAtomGroup("Ligand_Component_1", "L01", (1,), "ligand", "L01"),),
        "tpr-auto",
    )
    missing_chain = MultimerTopology(
        (
            MultimerAtomGroup("Protein_Chain_1", "C", (1,), "protein", "C"),
            MultimerAtomGroup("Protein_Chain_2", "D", (), "protein", "D"),
        ),
        (),
        (),
        "tpr-auto",
    )

    with pytest.raises(ValueError, match="empty"):
        empty.validate_for_multimer()
    with pytest.raises(ValueError, match="no detected protein"):
        ligand_only.validate_for_multimer()
    with pytest.raises(ValueError, match="omits detected protein chain.*D"):
        missing_chain.validate_for_multimer()


def test_tpr_detection_failure_is_nonfatal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")

    class Universe:
        def __init__(self, *_args, **_kwargs) -> None:
            raise RuntimeError("unsupported TPR")

    monkeypatch.setitem(sys.modules, "MDAnalysis", SimpleNamespace(Universe=Universe))

    result = inspect_tpr_multimer(topology, ())

    assert result.source == "unavailable"
    assert result.warning is not None
    assert "unsupported TPR" in result.warning
    assert result.protein_chain_count == 0


def test_legacy_config_without_key_migrates_from_selected_proteins() -> None:
    raw = {"components": {"proteins": ["chain_c", "chain_d"]}, "analysis": {}}
    merged = {"components": dict(raw["components"]), "analysis": {"multimer_mode": False}}

    migrate_multimer_analysis_config(raw, merged)

    assert merged["analysis"] == {
        "multimer_mode": True,
        "multimer_detection_source": "legacy-auto-migration",
        "detected_protein_chain_count": 2,
    }


def test_explicit_false_is_never_overwritten_by_migration() -> None:
    raw = {
        "components": {"proteins": ["chain_c", "chain_d"]},
        "analysis": {"multimer_mode": False, "multimer_detection_source": "user"},
    }
    merged = copy.deepcopy(raw)

    migrate_multimer_analysis_config(raw, merged)

    assert merged["analysis"]["multimer_mode"] is False
    assert merged["analysis"]["multimer_detection_source"] == "user"


def test_legacy_migration_falls_back_to_read_only_tpr_detection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")
    monkeypatch.setitem(sys.modules, "MDAnalysis", _fake_mdanalysis())
    raw = {"components": {}, "analysis": {}}
    merged = {"components": {}, "analysis": {"multimer_mode": False}}

    migrate_multimer_analysis_config(raw, merged, topology=topology)

    assert merged["analysis"] == {
        "multimer_mode": True,
        "multimer_detection_source": "legacy-auto-migration",
        "detected_protein_chain_count": 2,
    }


def test_load_config_migrates_before_default_false_hides_missing_key(tmp_path: Path) -> None:
    structure = tmp_path / "dimer.pdb"
    structure.write_text("END\n", encoding="ascii")
    project = tmp_path / "project.yaml"
    project.write_text(
        "\n".join((
            "project:",
            f"  input_structure: '{structure.as_posix()}'",
            "  output_directory: output",
            "components:",
            "  selected: [chain_c, chain_d]",
            "  proteins: [chain_c, chain_d]",
            "  ligands: []",
            "analysis: {}",
        )),
        encoding="utf-8",
    )

    loaded = load_config(project)

    assert loaded["analysis"]["multimer_mode"] is True
    assert loaded["analysis"]["multimer_detection_source"] == "legacy-auto-migration"
    assert loaded["analysis"]["detected_protein_chain_count"] == 2


def test_load_config_uses_existing_relative_production_tpr_for_legacy_migration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    structure = config_dir / "input.pdb"
    structure.write_text("END\n", encoding="ascii")
    production_tpr = tmp_path / "project-output" / "09_md" / "md.tpr"
    production_tpr.parent.mkdir(parents=True)
    production_tpr.write_bytes(b"read-only-tpr-sentinel")
    original_stat = production_tpr.stat()
    project = config_dir / "project.yaml"
    project.write_text(
        "\n".join((
            "project:",
            "  input_structure: input.pdb",
            "  output_directory: ../project-output",
            "components:",
            "  selected: [legacy_component]",
            "  proteins: [legacy_component]",
            "  ligands: []",
            "analysis: {}",
        )),
        encoding="utf-8",
    )
    observed: list[Path] = []
    fake = _fake_mdanalysis()
    original_universe = fake.Universe

    class Universe(original_universe):
        def __init__(self, filename: str, topology_format: str) -> None:
            observed.append(Path(filename).resolve())
            super().__init__(filename, topology_format)

    fake.Universe = Universe
    monkeypatch.setitem(sys.modules, "MDAnalysis", fake)

    loaded = load_config(project)

    assert observed == [production_tpr.resolve()]
    assert loaded["analysis"]["multimer_mode"] is True
    assert loaded["analysis"]["multimer_detection_source"] == "legacy-auto-migration"
    assert loaded["analysis"]["detected_protein_chain_count"] == 2
    assert production_tpr.read_bytes() == b"read-only-tpr-sentinel"
    assert production_tpr.stat().st_mtime_ns == original_stat.st_mtime_ns


@pytest.mark.parametrize(
    ("field", "value", "message"),
    (
        ("multimer_mode", 1, "multimer_mode"),
        ("multimer_detection_source", "protein_segments", "multimer_detection_source"),
        ("detected_protein_chain_count", True, "detected_protein_chain_count"),
        ("detected_protein_chain_count", -1, "detected_protein_chain_count"),
    ),
)
def test_multimer_config_validation_is_strict(field: str, value: object, message: str) -> None:
    config = _minimal_valid_config()
    config["analysis"][field] = value

    with pytest.raises(ConfigurationError, match=message):
        validate_config(config, require_files=False)
