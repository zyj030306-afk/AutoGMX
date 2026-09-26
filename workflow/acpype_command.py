"""Single ACPYPE command builder bound to SelectedMolecularState.

This is the only authority allowed to produce an ACPYPE command (V4 spec
section 4).  Two layers stay separate on purpose (section 28):

* ``validate_multiplicity`` answers the mathematical parity question.
* ``evaluate_standard_ligand_policy`` answers whether AutoGMX approves the
  standard automatic route.
"""
from __future__ import annotations
from typing import Sequence
from .chemical_state import SelectedMolecularState, validate_selected_state
from .errors import ConfigurationError
from .route_decision import evaluate_standard_ligand_policy


def validate_electron_multiplicity_parity(selected_state: SelectedMolecularState, multiplicity: int | None = None) -> None:
    """Mathematical consistency only: no route or policy decision here."""
    issues = validate_selected_state(selected_state)
    if issues:
        raise ConfigurationError("; ".join(issues))
    if multiplicity is not None and (type(multiplicity) is not int or multiplicity != selected_state.multiplicity):
        raise ConfigurationError("MULTIPLICITY_STATE_MISMATCH")
    parity = selected_state.validate_multiplicity(
        selected_state.multiplicity if multiplicity is None else multiplicity
    )
    if parity:
        raise ConfigurationError(parity)


def build_acpype_command(parameterization_input: str | Sequence[str], basename: str, selected_state: SelectedMolecularState, *, atom_type_model="gaff2", charge_method="bcc", multiplicity: int | None = None) -> list[str]:
    validate_electron_multiplicity_parity(selected_state, multiplicity)
    decision = evaluate_standard_ligand_policy(selected_state)
    if decision.status != "READY":
        raise ConfigurationError(
            f"{decision.reason_code}: {decision.detail or ''}".strip()
        )
    command = [parameterization_input] if isinstance(parameterization_input, str) else [str(item) for item in parameterization_input]
    return command + ["-b", basename, "-a", atom_type_model, "-c", charge_method, "-n", str(selected_state.net_formal_charge), "-m", str(selected_state.multiplicity)]
