from __future__ import annotations

from pathlib import Path
from typing import get_type_hints

from analysis import standalone
from workflow import pipeline
from workflow.checkpoint import CheckpointStore
from workflow.config import default_config_path, load_yaml
from workflow.runner import CommandRunner


def _protein_pdb(path: Path) -> None:
    path.write_text(
        "ATOM      1  N   ALA A   1       0.000   0.000   0.000  1.00  0.00           N  \n"
        "ATOM      2  CA  ALA A   1       1.450   0.000   0.000  1.00  0.00           C  \n"
        "ATOM      3  C   ALA A   1       2.100   1.300   0.000  1.00  0.00           C  \n"
        "ATOM      4  O   ALA A   1       1.600   2.400   0.000  1.00  0.00           O  \n"
        "END\n",
        encoding="utf-8",
    )


def test_real_gromacs_preflight_passes_runtime_runner_to_box_measurement(
    tmp_path: Path, monkeypatch,
) -> None:
    source = tmp_path / "protein.pdb"
    _protein_pdb(source)
    root = tmp_path / "project"
    config = load_yaml(default_config_path())
    config["project"]["input_structure"] = str(source)
    config["project"]["output_directory"] = str(root)
    config["components"].update({
        "selected": ["component_1"],
        "proteins": ["component_1"],
        "ligands": [],
        "primary_ligand": None,
    })
    config["environment"]["system_type"] = "protein-only"
    pipeline.initialize_directories(root)
    runtime_runner = CommandRunner(root / "logs", dry_run=False)
    checkpoints = CheckpointStore(root, config)
    environment = {
        "gromacs_executable": "gmx",
        "optional_tools": {},
        "gromacs_topology_dirs": [],
    }
    monkeypatch.setattr(
        pipeline,
        "create_runtime",
        lambda _config, require_gmx=True: (
            root, runtime_runner, checkpoints, environment,
        ),
    )
    monkeypatch.setattr(
        pipeline, "find_gromacs_topology_entry",
        lambda *_args, **_kwargs: tmp_path / "installed",
    )
    captured: dict[str, object] = {}

    def fake_measure(
        selected_pdb, comparison, *, runner, gmx, water_box, work_root,
    ):
        captured.update({
            "selected_pdb": selected_pdb,
            "runner": runner,
            "gmx": gmx,
            "water_box": water_box,
            "work_root": work_root,
        })
        result = dict(comparison)
        result["measurement_method"] = "controlled exact measurement"
        return result

    monkeypatch.setattr(pipeline, "measure_box_candidates", fake_measure)

    result = pipeline._validate_project_uncached(config, require_gmx=True)

    assert captured["runner"] is runtime_runner
    assert captured["gmx"] == "gmx"
    assert Path(captured["selected_pdb"]).is_file()
    assert result["box_comparison"]["measurement_method"] == (
        "controlled exact measurement"
    )


def test_standalone_cache_annotations_resolve_without_missing_names() -> None:
    hints = get_type_hints(standalone._load_complete_analysis_cache)
    assert hints["signature_payload"] == standalone.Mapping[str, standalone.Any]
