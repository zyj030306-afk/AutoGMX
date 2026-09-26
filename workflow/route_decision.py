"""Fail-closed route classification for chemistry requiring special handling."""
from __future__ import annotations
from dataclasses import dataclass
@dataclass(frozen=True)
class RouteDecision:
    route: str
    status: str
    reason_code: str | None = None
    capability_status: str | None = None
    detail: str | None = None

def classify_route(*, metal=False, covalent=False, modified_residue=False, open_shell=False) -> RouteDecision:
    if metal: return RouteDecision("SPECIAL_METAL_ROUTE", "BLOCKED", "METAL_SPECIES_REQUIRES_SPECIAL_ROUTE", "UNSUPPORTED_IN_CURRENT_BUILD")
    if covalent: return RouteDecision("COVALENT_LIGAND_ROUTE", "BLOCKED", "COVALENT_LIGAND_REQUIRES_SPECIAL_ROUTE", "UNSUPPORTED_IN_CURRENT_BUILD")
    if modified_residue: return RouteDecision("MODIFIED_RESIDUE_ROUTE", "BLOCKED", "MODIFIED_RESIDUE_REQUIRES_SPECIAL_ROUTE", "UNSUPPORTED_IN_CURRENT_BUILD")
    if open_shell: return RouteDecision("OPEN_SHELL_ROUTE", "BLOCKED", "OPEN_SHELL_REQUIRES_EXPERT_REVIEW", None)
    return RouteDecision("STANDARD_CLOSED_SHELL_ROUTE", "READY")


def evaluate_standard_route(
    *, electron_count: int, multiplicity: int = 1,
    radical_electrons: int = 0, metal: bool = False,
) -> RouteDecision:
    """Decide whether AutoGMX's standard automatic ligand route may run.

    Deliberately separate from the mathematical electron/multiplicity parity
    check (V4 spec section 28): parity can be valid while the automatic route is
    still not approved.  An odd electron count only proves that
    ``multiplicity = 1`` is impossible; it never proves which open-shell state
    is the physical ground state, so it must not be auto-assigned ``M = 2``.
    """
    if metal:
        return RouteDecision(
            "SPECIAL_METAL_ROUTE", "BLOCKED", "METAL_SPECIES_REQUIRES_SPECIAL_ROUTE",
            "UNSUPPORTED_IN_CURRENT_BUILD",
            "metal-containing ligands need the dedicated heme/metal workflow",
        )
    if multiplicity != 1:
        # An explicitly requested open-shell state is mathematically checkable
        # but still outside the approved automatic route.
        return RouteDecision(
            "OPEN_SHELL_ROUTE", "BLOCKED", "OPEN_SHELL_REQUIRES_EXPERT_REVIEW", None,
            f"multiplicity {multiplicity} requires expert review; parity being "
            "valid is not route approval",
        )
    if radical_electrons > 0:
        return RouteDecision(
            "OPEN_SHELL_ROUTE", "BLOCKED", "OPEN_SHELL_CANDIDATE", None,
            f"candidate encodes {radical_electrons} radical electron(s); the standard "
            "automatic route does not approve open-shell parameterization",
        )
    if electron_count % 2 != 0:
        return RouteDecision(
            "OPEN_SHELL_ROUTE", "BLOCKED", "ODD_ELECTRON_COUNT", None,
            f"candidate has {electron_count} electrons, so multiplicity 1 is "
            "impossible; no physical ground state is assumed",
        )
    return RouteDecision(
        "STANDARD_CLOSED_SHELL_ROUTE", "READY", None, None,
        "AUTO_APPROVED_STANDARD_LIGAND",
    )


def evaluate_standard_ligand_policy(state) -> RouteDecision:
    """Route policy for one SelectedMolecularState."""
    return evaluate_standard_route(
        electron_count=int(getattr(state, "electron_count", 0) or 0),
        multiplicity=getattr(state, "multiplicity", 1),
        radical_electrons=int(getattr(state, "radical_electrons", 0) or 0),
        metal=bool(getattr(state, "metal", False)),
    )
