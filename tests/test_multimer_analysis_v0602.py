"""Shared multimer PBC preprocessing regressions for AutoGMX 0.6.02."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.multimer import MultimerAtomGroup, MultimerTopology
from analysis.pipeline import (
    _configured_ligand_resnames,
    _validated_project_multimer_fingerprint,
)
from analysis.standalone import (
    ANALYSIS_CACHE_SCHEMA,
    AnalysisInputs,
    _analysis_cache_signature,
    estimate_analysis_command_count,
    estimate_analysis_operation_plan,
    run_standalone_analysis,
)
from analysis.standard import run_standard_analyses
from analysis.plotting import split_nonmonotonic_x
from analysis.trajectory import MULTIMER_PBC_PIPELINE, preprocess_trajectory
from analysis.vmd_integration import MULTIMER_PBC_PIPELINE as VMD_MULTIMER_PBC_PIPELINE


@dataclass(frozen=True)
class _Call:
    argv: list[str]
    stdin: str | None


class _RecordingRunner:
    def __init__(self) -> None:
        self.calls: list[_Call] = []

    def run(self, command, **kwargs):
        argv = [str(item) for item in command]
        self.calls.append(_Call(argv, kwargs.get("stdin")))
        for output in kwargs.get("expected_outputs", ()):  # pragma: no branch
            path = Path(output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"output")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
    paths = tuple(tmp_path / name for name in ("md.tpr", "md.xtc", "index.ndx"))
    for path in paths:
        path.write_bytes(b"input")
    return paths


def _groups() -> dict[str, int]:
    return {
        "System": 0,
        "Solute": 1,
        "Backbone": 4,
        "Complex": 9,
        "Multimer_Aggregate": 10,
    }


def _resolved_groups() -> dict[str, int]:
    return {
        "System": 0,
        "Protein": 1,
        "Backbone": 2,
        "C-alpha": 3,
        "Complex": 4,
        "Multimer_Aggregate": 5,
        "Protein_Chain_1": 6,
        "Protein_Chain_1_Backbone": 7,
        "Protein_Chain_2": 8,
        "Protein_Chain_2_Backbone": 9,
        "Ligand_Component_1": 10,
        "Ligand_Component_2": 11,
        "Ligand_L01": 12,
        "Ligand_L02": 13,
    }


def _standard_options(**enabled: bool) -> dict[str, object]:
    options = {
        name: False
        for name in (
            "rmsd", "rmsf", "gyration", "hbond", "sasa", "distance",
            "contacts", "secondary_structure", "pca", "clustering",
            "dccm", "residue_contact_matrix",
        )
    }
    options.update(enabled)
    options["multimer_mode"] = True
    return options


def _with_relative_ligand_role(tmp_path: Path, options: dict[str, object]) -> Path:
    path = tmp_path / "receptor_relative_ligand.xtc"
    path.write_bytes(b"synthetic receptor-relative ligand frames")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    options["receptor_relative_ligand_trajectory"] = str(path)
    options["trajectory_role_evidence"] = {
        "ReceptorRelativeLigandTrajectory": {
            "role": "ReceptorRelativeLigandTrajectory", "path": str(path),
            "sha256": digest, "parent_role": "geometry", "parent_sha256": "a" * 64,
        },
    }
    options["ligand_image_definition"] = {
        "status": "VALID", "trajectory_role": "ReceptorRelativeLigandTrajectory",
        "image_anchor": "Protein", "mapping_policy": "continuous minimum-image displacement",
        "pocket_tether": False,
    }
    return path


def _command_modes(commands: list[list[str]]) -> list[str]:
    modes: list[str] = []
    for command in commands:
        if "-dump" in command:
            modes.append("dump")
        elif "-fit" in command:
            modes.append("fit")
        elif "-pbc" in command:
            modes.append(command[command.index("-pbc") + 1])
    return modes


def test_multimer_pipeline_constant_is_shared_with_vmd() -> None:
    assert MULTIMER_PBC_PIPELINE == (
        "whole -> cluster(Multimer_Aggregate) -> mol-center -> rot+trans fit"
    )
    assert VMD_MULTIMER_PBC_PIPELINE is MULTIMER_PBC_PIPELINE


def test_multimer_rmsd_expands_to_whole_chains_and_ligands(
    tmp_path: Path,
) -> None:
    tpr, xtc, index = _inputs(tmp_path)
    runner = _RecordingRunner()

    options = _standard_options(rmsd=True)
    relative_path = _with_relative_ligand_role(tmp_path, options)
    result = run_standard_analyses(
        "gmx", tpr, xtc, tpr, index, tmp_path / "analysis",
        _resolved_groups(), options, runner,
    )

    relative = {
        Path(path).relative_to(tmp_path / "analysis").as_posix()
        for path in result["produced"]
    }
    assert {
        "rmsd/multimer/multimer.xvg",
        "rmsd/by_chain/chain_1.xvg",
        "rmsd/by_chain/chain_2.xvg",
        "rmsd/by_ligand/ligand_1.xvg",
        "rmsd/by_ligand/ligand_2.xvg",
    } <= relative
    calls_by_output = {
        Path(call.argv[call.argv.index("-o") + 1]).relative_to(
            tmp_path / "analysis"
        ).as_posix(): call
        for call in runner.calls
        if "-o" in call.argv
    }
    assert calls_by_output["rmsd/multimer/multimer.xvg"].stdin == "2\n5\n"
    assert calls_by_output["rmsd/by_chain/chain_1.xvg"].stdin == "7\n7\n"
    assert calls_by_output["rmsd/by_chain/chain_2.xvg"].stdin == "9\n9\n"
    assert calls_by_output["rmsd/by_ligand/ligand_1.xvg"].stdin == "2\n10\n"
    assert calls_by_output["rmsd/by_ligand/ligand_1.xvg"].argv[
        calls_by_output["rmsd/by_ligand/ligand_1.xvg"].argv.index("-f") + 1
    ] == str(relative_path)
    assert "rmsd/ligand_component_1_after_protein_fit.xvg" not in relative
    assert "rmsd/ligand_component_2_after_protein_fit.xvg" not in relative
    assert "rmsd/ligand_l01_after_protein_fit.xvg" in relative
    assert "rmsd/ligand_l02_after_protein_fit.xvg" in relative
    chain_provenance = result["provenance"][
        str(tmp_path / "analysis" / "rmsd" / "by_chain" / "chain_1.xvg")
    ]
    assert chain_provenance["selection"]["fit"] == (
        "Protein_Chain_1_Backbone"
    )
    assert chain_provenance["selection"]["measure"] == (
        "Protein_Chain_1_Backbone"
    )


def test_multimer_rmsf_is_component_resolved_without_cross_component_series(
    tmp_path: Path,
) -> None:
    tpr, xtc, index = _inputs(tmp_path)
    runner = _RecordingRunner()

    options = _standard_options(rmsf=True)
    relative_path = _with_relative_ligand_role(tmp_path, options)
    result = run_standard_analyses(
        "gmx", tpr, xtc, tpr, index, tmp_path / "analysis",
        _resolved_groups(), options, runner,
    )

    relative = {
        Path(path).relative_to(tmp_path / "analysis").as_posix()
        for path in result["produced"]
    }
    assert {
        "rmsf/by_chain/chain_1.xvg",
        "rmsf/by_chain/chain_2.xvg",
        "rmsf/by_ligand/ligand_1.xvg",
        "rmsf/by_ligand/ligand_2.xvg",
    } <= relative
    assert not any(path.startswith("rmsf/multimer/") for path in relative)
    calls_by_output = {
        Path(call.argv[call.argv.index("-o") + 1]).relative_to(
            tmp_path / "analysis"
        ).as_posix(): call
        for call in runner.calls
        if "-o" in call.argv
    }
    chain = calls_by_output["rmsf/by_chain/chain_1.xvg"]
    ligand = calls_by_output["rmsf/by_ligand/ligand_1.xvg"]
    assert chain.stdin == "6\n"
    assert "-res" in chain.argv
    assert ligand.stdin == "10\n"
    assert "-res" not in ligand.argv
    assert ligand.argv[ligand.argv.index("-f") + 1] == str(relative_path)
    for output in (
        "rmsf/by_chain/chain_1.xvg",
        "rmsf/by_chain/chain_2.xvg",
        "rmsf/by_ligand/ligand_1.xvg",
        "rmsf/by_ligand/ligand_2.xvg",
    ):
        provenance = result["provenance"][str(tmp_path / "analysis" / output)]
        assert provenance["selection"]["fit"] == "Backbone"


def test_rmsf_legacy_chain_reset_is_split_without_synthetic_values() -> None:
    import numpy as np

    segments = split_nonmonotonic_x(
        np.array([1, 2, 3, 1, 2]),
        np.array([0.1, 0.2, 0.3, 0.4, 0.5]),
    )

    assert [segment[0].tolist() for segment in segments] == [[1, 2, 3], [1, 2]]
    assert [segment[1].tolist() for segment in segments] == [
        [0.1, 0.2, 0.3], [0.4, 0.5]
    ]
    assert sum(len(segment[0]) for segment in segments) == 5


def test_multimer_report_explains_whole_vs_self_fit_and_dissociation_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from analysis.scientific_report import generate_scientific_report

    monkeypatch.setattr(
        "analysis.scientific_report._write_pdf",
        lambda *_args, **_kwargs: None,
    )
    report = generate_scientific_report(
        tmp_path,
        {},
        ["rmsd", "rmsf"],
        {
            "produced": [],
            "warnings": [],
            "analysis_outcomes": [],
            "multimer_mode": True,
        },
        [],
    )

    markdown = Path(report["markdown"]).read_text(encoding="utf-8")
    assert "三级＋四级结构变化" in markdown
    assert "逐链自身拟合 RMSD" in markdown
    assert "不能单独证明二聚体解离" in markdown
    assert "链间距离、接触数和界面氢键" in markdown


def test_numerical_multimer_preprocess_uses_four_stage_pipeline(
    tmp_path: Path,
) -> None:
    tpr, xtc, index = _inputs(tmp_path)
    runner = _RecordingRunner()

    result = preprocess_trajectory(
        "gmx",
        tpr,
        xtc,
        index,
        tmp_path / "processed",
        _groups(),
        runner,
        multimer_mode=True,
        frame_stride=5,
        start_ps=1000.0,
        end_ps=5000.0,
    )

    commands = [call.argv for call in runner.calls]
    assert _command_modes(commands) == ["whole", "cluster", "mol", "dump", "fit", "dump"]
    assert runner.calls[0].stdin == "0\n"
    assert runner.calls[1].stdin == "10\n0\n"
    assert runner.calls[2].stdin == "10\n0\n"
    assert runner.calls[3].stdin == "0\n"
    assert commands[3][commands[3].index("-f") + 1] == str(result["geometry"])
    assert runner.calls[4].stdin == "4\n0\n"
    assert runner.calls[5].stdin == "0\n"
    assert all("nojump" not in command for command in commands)
    for flag, expected in (("-b", "1000"), ("-e", "5000")):
        assert commands[0][commands[0].index(flag) + 1] == expected
        assert all(flag not in command for command in commands[1:])
    # Multimer preprocessing has its own whole→cluster→center policy; any
    # performance stride is applied only after this PBC sequence.
    assert "-skip" not in commands[0]
    assert result["whole"].name == "md_whole.xtc"
    assert result["clustered"].name == "md_cluster.xtc"
    assert {"whole", "clustered", "centered", "geometry", "geometry_reference", "fitted", "reference"} <= result.keys()
    assert "nojump" not in result


def test_multimer_missing_aggregate_never_falls_back(tmp_path: Path) -> None:
    tpr, xtc, index = _inputs(tmp_path)
    groups = _groups()
    groups.pop("Multimer_Aggregate")
    runner = _RecordingRunner()

    with pytest.raises(ValueError, match="Multimer_Aggregate"):
        preprocess_trajectory(
            "gmx",
            tpr,
            xtc,
            index,
            tmp_path / "processed",
            groups,
            runner,
            multimer_mode=True,
        )

    assert runner.calls == []


@pytest.mark.parametrize("invalid", [1, 0, "yes", None])
def test_multimer_mode_requires_an_actual_boolean(
    tmp_path: Path,
    invalid: object,
) -> None:
    tpr, xtc, index = _inputs(tmp_path)
    runner = _RecordingRunner()

    with pytest.raises(ValueError, match="布尔"):
        preprocess_trajectory(
            "gmx",
            tpr,
            xtc,
            index,
            tmp_path / "processed",
            _groups(),
            runner,
            multimer_mode=invalid,  # type: ignore[arg-type]
        )

    assert runner.calls == []


def _standalone_inputs(tmp_path: Path) -> AnalysisInputs:
    topology = tmp_path / "md.tpr"
    trajectory = tmp_path / "md.xtc"
    coordinates = tmp_path / "md.gro"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    coordinates.write_text(
        "test\n4\n"
        "    1ALA      N    1   0.000   0.000   0.000\n"
        "    1ALA     CA    2   0.100   0.000   0.000\n"
        "    2GLY      N    3   0.200   0.000   0.000\n"
        "    2GLY     CA    4   0.300   0.000   0.000\n"
        "   3.00000   3.00000   3.00000\n",
        encoding="utf-8",
    )
    return AnalysisInputs(
        topology=topology, trajectory=trajectory, coordinates=coordinates,
    )


def _multimer_topology() -> MultimerTopology:
    return MultimerTopology(
        protein_groups=(
            MultimerAtomGroup(
                "Protein_Chain_1", "chain A", (1, 2), "protein",
            ),
            MultimerAtomGroup(
                "Protein_Chain_2", "chain B", (3, 4), "protein",
            ),
        ),
        protein_backbone_groups=(
            MultimerAtomGroup(
                "Protein_Chain_1_Backbone", "chain A backbone",
                (1, 2), "protein_backbone",
            ),
            MultimerAtomGroup(
                "Protein_Chain_2_Backbone", "chain B backbone",
                (3, 4), "protein_backbone",
            ),
        ),
        ligand_groups=(),
        source="tpr-auto",
    )


def test_project_ligand_resnames_use_selected_config_not_component_group_names() -> None:
    config = {
        "components": {"ligands": ["ligand_b", "ligand_a"]},
        "ligands": {
            "ligand_a": {"residue_name": "L01"},
            "ligand_b": {"residue_name": "L02"},
        },
        "ligand": {"residue_name": "OLD"},
    }

    assert _configured_ligand_resnames(config) == ("L02", "L01")


def test_project_multimer_fingerprint_requires_exact_ndx_ligand_membership(
    tmp_path: Path,
) -> None:
    contract = MultimerTopology(
        protein_groups=(
            MultimerAtomGroup("Protein_Chain_1", "chain A", (1, 2), "protein"),
            MultimerAtomGroup("Protein_Chain_2", "chain B", (3, 4), "protein"),
        ),
        protein_backbone_groups=(),
        ligand_groups=(
            MultimerAtomGroup("Ligand_Component_1", "L01", (5, 6), "ligand"),
            MultimerAtomGroup("Ligand_Component_2", "L02", (7, 8), "ligand"),
        ),
        source="tpr-auto",
    )
    index = tmp_path / "index.ndx"
    index.write_text(
        "[ System ]\n1 2 3 4 5 6 7 8\n"
        "[ Multimer_Aggregate ]\n1 2 3 4 5 6\n",
        encoding="ascii",
    )

    with pytest.raises(ValueError, match="成员不一致"):
        _validated_project_multimer_fingerprint(index, contract)

    index.write_text(
        "[ System ]\n1 2 3 4 5 6 7 8\n"
        "[ Multimer_Aggregate ]\n1 2 3 4 5 6 7 8\n",
        encoding="ascii",
    )
    assert _validated_project_multimer_fingerprint(index, contract) == (
        contract.aggregate_fingerprint
    )


def test_cache_signature_separates_monomer_and_multimer(tmp_path: Path) -> None:
    inputs = _standalone_inputs(tmp_path)
    mono, mono_payload = _analysis_cache_signature(
        inputs,
        ["rmsd"],
        start_ns=0.0,
        end_ns=None,
        gmx="missing-gmx",
        max_analysis_frames=5000,
        analysis_cpu_threads=1,
        generate_complex_only=False,
        animation_max_frames=180,
        animation_fps=20,
        language="zh",
        multimer_mode=False,
        aggregate_fingerprint=None,
    )
    multi, multi_payload = _analysis_cache_signature(
        inputs,
        ["rmsd"],
        start_ns=0.0,
        end_ns=None,
        gmx="missing-gmx",
        max_analysis_frames=5000,
        analysis_cpu_threads=1,
        generate_complex_only=False,
        animation_max_frames=180,
        animation_fps=20,
        language="zh",
        multimer_mode=True,
        aggregate_fingerprint="abc123",
    )

    assert ANALYSIS_CACHE_SCHEMA == 7
    assert mono != multi
    assert mono_payload["multimer_mode"] is False
    assert multi_payload["multimer_mode"] is True
    assert multi_payload["aggregate_group"] == "Multimer_Aggregate"
    assert multi_payload["aggregate_fingerprint"] == "abc123"
    assert multi_payload["pbc_pipeline"] == MULTIMER_PBC_PIPELINE


def test_cache_signature_separates_primary_ligands(tmp_path: Path) -> None:
    tpr, xtc, _index = _inputs(tmp_path)
    executable = tmp_path / "gmx.exe"
    executable.write_bytes(b"gmx")
    common = dict(
        topology=tpr,
        trajectory=xtc,
        ligand_resnames=["L01", "L02"],
    )
    first = AnalysisInputs(**common, primary_ligand_resname="L01")
    second = AnalysisInputs(**common, primary_ligand_resname="L02")
    kwargs = dict(
        start_ns=0.0,
        end_ns=None,
        gmx=str(executable),
        max_analysis_frames=5000,
        analysis_cpu_threads=0,
        generate_complex_only=False,
        animation_max_frames=180,
        animation_fps=20,
        language="zh",
        multimer_mode=False,
        aggregate_fingerprint=None,
    )

    first_signature, first_payload = _analysis_cache_signature(
        first, ["rmsd"], **kwargs,
    )
    second_signature, second_payload = _analysis_cache_signature(
        second, ["rmsd"], **kwargs,
    )

    assert first_signature != second_signature
    assert first_payload["primary_ligand_resname"] == "L01"
    assert second_payload["primary_ligand_resname"] == "L02"


def test_multimer_command_estimate_includes_component_expansion(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    tpr, xtc, _index = _inputs(tmp_path)
    inputs = AnalysisInputs(
        topology=tpr,
        trajectory=xtc,
        ligand_resnames=["L01", "L02"],
    )
    base_contract = _multimer_topology()
    contract = MultimerTopology(
        protein_groups=base_contract.protein_groups,
        protein_backbone_groups=base_contract.protein_backbone_groups,
        ligand_groups=(
            MultimerAtomGroup(
                "Ligand_Component_1", "L01", (5, 6), "ligand",
            ),
            MultimerAtomGroup(
                "Ligand_Component_2", "L02", (7, 8), "ligand",
            ),
        ),
        source="tpr-auto",
    )
    monkeypatch.setattr(
        "analysis.standalone.inspect_tpr_multimer",
        lambda *_args, **_kwargs: contract,
    )

    count = estimate_analysis_command_count(
        inputs,
        ["rmsd", "rmsf"],
        include_capability_probe=False,
        multimer_mode=True,
    )
    operations = estimate_analysis_operation_plan(
        inputs,
        ["rmsd", "rmsf"],
        include_capability_probe=False,
        multimer_mode=True,
    )

    assert operations.count("rms") == 10
    assert operations.count("rmsf") == 8
    assert operations.count("trjconv:pbc") == 4
    assert count == len(operations)


@pytest.mark.parametrize("invalid", [1, 0, "yes", None])
def test_standalone_multimer_mode_requires_actual_boolean(
    tmp_path: Path, invalid: object,
) -> None:
    with pytest.raises(ValueError, match="布尔"):
        run_standalone_analysis(
            _standalone_inputs(tmp_path),
            tmp_path / "out",
            ["rmsd"],
            multimer_mode=invalid,  # type: ignore[arg-type]
            runner=_RecordingRunner(),
        )


def test_command_estimate_counts_multimer_cluster_and_validates_boolean(
    tmp_path: Path,
) -> None:
    inputs = _standalone_inputs(tmp_path)
    monomer = estimate_analysis_command_count(
        inputs, ["rmsd"], include_capability_probe=False, multimer_mode=False,
    )
    multimer = estimate_analysis_command_count(
        inputs, ["rmsd"], include_capability_probe=False, multimer_mode=True,
    )
    # One extra cluster preprocessing command plus the overall multimer RMSD.
    # Per-chain/component additions are counted when TPR inspection resolves them.
    assert multimer == monomer + 2
    with pytest.raises(ValueError, match="布尔"):
        estimate_analysis_command_count(
            inputs, ["rmsd"], multimer_mode="yes",  # type: ignore[arg-type]
        )


@pytest.mark.parametrize("validated_preprocess", [True, False])
def test_standalone_multimer_mode_reaches_index_and_preprocessor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, validated_preprocess: bool,
) -> None:
    from analysis import standalone as standalone_module

    inputs = _standalone_inputs(tmp_path)
    seen: dict[str, object] = {}
    contract = _multimer_topology()
    monkeypatch.setattr(
        standalone_module, "inspect_tpr_multimer", lambda *_a, **_k: contract,
    )
    def build_index(*args, **kwargs):
        seen.update(index_multimer_required=kwargs.get("multimer_required"))
        Path(args[2]).write_text("[ System ]\n1 2 3\n", encoding="utf-8")
        return {"System": 0, "Solute": 1, "Protein": 2, "Backbone": 3,
                "Complex": 4, "Multimer_Aggregate": 5}

    monkeypatch.setattr(standalone_module, "write_augmented_analysis_index", build_index)
    monkeypatch.setattr(
        standalone_module,
        "choose_analysis_sampling",
        lambda *_a, **_k: {
            "frame_stride": 1,
            "selected_interval_frames": 1,
            "estimated_analyzed_frames": 1,
        },
    )
    monkeypatch.setattr(
        standalone_module,
        "probe_analysis_features",
        lambda *_a, **_k: {
            "schema_version": 3,
            "version_command_ok": True,
            "gromacs_version": "2026.2",
            "help_commands": {
                "hbond": True, "hbond-legacy": True, "gyrate": True,
                "gyrate-legacy": True, "dssp": True, "do_dssp": True,
                "covar": True, "anaeig": True,
            },
            "features": {
                "gromacs_version": "2026.2",
                "hbond_backend": "modern-selection",
                "hbond_geometry": {
                    "distance_cutoff_nm": 0.35, "angle_cutoff_degrees": 30.0,
                    "donor_elements": ["N", "O"], "acceptor_elements": ["N", "O"],
                    "resolved": True,
                },
                "gyrate_backend": "modern",
                "dssp_command": True, "do_dssp_command": False,
                "pca_fit_flag": ["-nofit"],
                "covar_boolean_options": {
                    "fit": {"toggle_supported": True, "default": True},
                    "pbc": {"toggle_supported": True, "default": True},
                },
                "anaeig_boolean_options": {
                    "fit": {"toggle_supported": False},
                    "pbc": {"toggle_supported": True, "default": True},
                },
                "pbc_disable_flags": {"rms": "-nopbc", "covar": "-nopbc"},
            },
        },
    )
    def preprocess(*args, **kw):
        seen.update(preprocess_multimer_mode=kw.get("multimer_mode"))
        output = Path(args[4])
        output.mkdir(parents=True, exist_ok=True)
        clustered = output / "md_cluster.xtc"
        clustered.write_bytes(inputs.trajectory.read_bytes())
        fitted = output / "md_fitted.xtc"
        fitted.write_bytes(inputs.trajectory.read_bytes())
        reference = output / "reference.gro"
        reference.write_bytes(inputs.coordinates.read_bytes())
        boundary = getattr(args[6], "boundary", None)
        if boundary is not None:
            boundary.register_generated(clustered, parents=[inputs.trajectory], role="clustered")
            boundary.register_generated(fitted, parents=[clustered], role="aligned")
            boundary.register_generated(reference, parents=[fitted], role="reference")
        geometry_hash = hashlib.sha256(inputs.trajectory.read_bytes()).hexdigest()
        result = {
            "fitted": fitted,
            "geometry": fitted,
            "geometry_reference": reference,
            "trajectory_roles": {"geometry": {
                "role": "geometry", "path": str(fitted.resolve()),
                "sha256": geometry_hash, "source_sha256": geometry_hash,
            }, "aligned": {"role": "aligned", "path": str(fitted.resolve()),
                           "sha256": geometry_hash, "source_sha256": geometry_hash,
                           "parent_sha256": geometry_hash}},
            "reference": reference,
        }
        if validated_preprocess:
            result.update({
                "clustered": clustered,
                "trajectory_policy": MULTIMER_PBC_PIPELINE,
                "aggregate_group": "Multimer_Aggregate",
            })
        return result

    monkeypatch.setattr(standalone_module, "preprocess_trajectory", preprocess)
    monkeypatch.setattr(
        standalone_module,
        "prepare_heavy_analysis_trajectory",
        lambda *_a, **_k: {
            "trajectory": tmp_path / "out" / "processed" / "md_fitted.xtc",
            "frame_stride": 1,
            "estimated_output_frames": 1,
            "shared": False,
        },
    )
    monkeypatch.setattr(
        standalone_module,
        "prepare_v10_spatial_analysis_trajectories",
        lambda *_a, **kw: (
            seen.update(multichain_geometry_evidence=kw.get("multichain_geometry_evidence"))
            or {"trajectory_roles": {}, "analysis_commands": {}}
        ),
    )
    monkeypatch.setattr(
        standalone_module,
        "run_standard_analyses",
        lambda *_a, **_k: {
            "produced": [], "warnings": [], "analysis_outcomes": [],
            "provenance": {}, "analysis_cpu_threads": 1,
        },
    )
    monkeypatch.setattr(
        standalone_module, "generate_scientific_report", lambda *_a, **_k: {},
    )

    summary = run_standalone_analysis(
        inputs,
        tmp_path / "out",
        [],
        multimer_mode=True,
        runner=_RecordingRunner(),
    )

    assert seen["index_multimer_required"] is True
    assert seen["preprocess_multimer_mode"] is True
    evidence = seen["multichain_geometry_evidence"]
    if validated_preprocess:
        assert evidence["status"] == "VALID"
        assert evidence["receptor_coherent"] is True
        assert evidence["pbc_pipeline"] == MULTIMER_PBC_PIPELINE
    else:
        assert evidence is None
    assert summary["multimer_mode"] is True
    assert summary["aggregate_group"] == "Multimer_Aggregate"
    assert summary["aggregate_fingerprint"] == contract.aggregate_fingerprint
    plan = __import__("json").loads(
        Path(summary["analysis_plan"]).read_text(encoding="utf-8")
    )
    assert plan["multimer_mode"] is True
    assert plan["aggregate_fingerprint"] == contract.aggregate_fingerprint
    assert plan["status"] == "preparation_only"
    assert plan["trust_status"] == summary["trust_status"] == "LEGACY_UNVERIFIED"
    assert Path(summary["analysis_plan"]).is_relative_to(tmp_path / "out" / "evidence")
    assert not (tmp_path / "out" / "analysis_plan.json").exists()
    assert plan["object_registry"]["aggregate_group"] == "Multimer_Aggregate"
    assert plan["preprocessing_tasks"]
    for role in ("geometry", "aligned"):
        assert Path(plan["trajectory_roles"][role]["path"]).is_file()
    assert (tmp_path / "out" / "processed" / "md_cluster.xtc").is_file()
    assert (tmp_path / "out" / "processed" / "reference.gro").is_file()
    assert (tmp_path / "out" / "index.ndx").is_file()
    assert Path(summary["sampling_record"]).is_file()
    assert not summary["cache_hit"] and not summary["report"]
    assert not (tmp_path / "out" / "manifest" / ".publication.owner").exists()
