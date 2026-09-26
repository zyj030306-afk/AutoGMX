"""Regression for the resume-stage atom list reaching structural-water selection."""

from __future__ import annotations

import pytest

from workflow import pipeline


class _Checkpoints:
    def is_complete(self, *_args, **_kwargs) -> bool:
        return True


class _ReachedStructuralWaterSelection(RuntimeError):
    pass


def test_prepare_project_passes_identified_atoms_to_structural_water_selector(
    tmp_path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    atoms = [object(), object()]
    components = [object()]
    environment = {"gromacs_executable": "gmx"}

    monkeypatch.setattr(
        pipeline, "validate_project",
        lambda *_args, **_kwargs: {"environment": environment},
    )
    monkeypatch.setattr(
        pipeline, "create_runtime",
        lambda *_args, **_kwargs: (
            tmp_path, object(), _Checkpoints(), environment,
        ),
    )
    monkeypatch.setattr(
        pipeline, "identify_components", lambda _path: (atoms, components),
    )
    monkeypatch.setattr(
        pipeline, "recommend_solvent_plan",
        lambda *_args, **_kwargs: {"blocking": []},
    )
    monkeypatch.setattr(
        pipeline, "write_solvent_selection_report", lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        pipeline, "selected_component_ids", lambda _config: ["component_1"],
    )
    monkeypatch.setattr(
        pipeline, "find_components_by_id", lambda _components, _ids: components,
    )
    monkeypatch.setattr(
        pipeline, "_validate_component_roles",
        lambda *_args, **_kwargs: {"proteins": ["component_1"], "ligands": []},
    )

    def structural_water_selector(actual_atoms, actual_components, selected, config):
        assert actual_atoms is atoms
        assert actual_components is components
        assert selected is components
        raise _ReachedStructuralWaterSelection

    monkeypatch.setattr(
        pipeline, "_select_structural_waters", structural_water_selector,
    )

    config = {
        "project": {"input_structure": str(tmp_path / "input.pdb")},
    }
    with pytest.raises(_ReachedStructuralWaterSelection):
        pipeline.prepare_project(config)

