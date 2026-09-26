"""Canonical P450 catalytic-state names and conservative validation."""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from .models import P450CatalyticState


class P450StateRegistry:
    NAMES = (
        "FERRIC_RESTING", "FERRIC_SUBSTRATE_BOUND", "FERROUS", "DIOXY",
        "PEROXO", "HYDROPEROXO_COMPOUND_0", "COMPOUND_I", "COMPOUND_II",
        "INHIBITOR_COORDINATED", "CUSTOM",
    )

    @classmethod
    def get(cls, name: str) -> P450CatalyticState:
        key = str(name or "").upper()
        if key not in cls.NAMES:
            raise KeyError(f"unknown P450 catalytic state: {name}")
        return P450CatalyticState(state=key)

    @classmethod
    def validate(cls, state: P450CatalyticState) -> list[dict[str, Any]]:
        issues: list[dict[str, Any]] = []
        if state.state not in cls.NAMES:
            issues.append({"code": "P450_STATE_UNCONFIRMED", "message": "unknown catalytic state"})
        required = {
            "oxidation_state": state.oxidation_state,
            "spin_state": state.spin_state,
            "multiplicity": state.multiplicity,
            "coordination_number": state.coordination_number,
            "proximal_ligand": state.proximal_ligand,
            "parameter_source": state.parameter_source,
        }
        for key, value in required.items():
            if value in (None, "", "unconfirmed", 0):
                issues.append({"code": "P450_STATE_UNCONFIRMED", "field": key})
        if state.state in {"DIOXY", "PEROXO", "HYDROPEROXO_COMPOUND_0", "COMPOUND_I", "COMPOUND_II"}:
            if not state.reactive_oxygen_species or not state.electronic_state:
                issues.append({"code": "P450_STATE_UNCONFIRMED", "message": "reactive oxygen/electronic state required"})
        if state.state == "COMPOUND_I" and not state.oxygen_protonation_state:
            issues.append({"code": "P450_STATE_UNCONFIRMED", "message": "Compound I oxygen protonation state required"})
        return issues
