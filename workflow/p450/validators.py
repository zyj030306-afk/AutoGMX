"""P450 mechanism/redox consistency validation (I28)."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Mapping
from .models import P450RedoxInputModel

@dataclass(frozen=True)
class ValidationIssue:
    code: str
    severity: str
    message: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "severity": self.severity, "message": self.message, "evidence": dict(self.evidence)}

class MechanismRedoxConsistencyValidator:
    @staticmethod
    def validate(mechanistic_class: str, redox_input: P450RedoxInputModel, catalytic_mode: str, provenance: Mapping[str, Any] | None = None) -> list[ValidationIssue]:
        mechanism = str(mechanistic_class or "UNKNOWN").upper()
        mode = str(catalytic_mode or "").upper()
        donor = redox_input.electron_donor.kind.upper()
        oxidant = redox_input.oxidant_source.kind.upper()
        evidence = {"mechanistic_class": mechanism, "electron_donor": donor, "oxidant_source": oxidant, "catalytic_mode": mode}
        if provenance: evidence["provenance"] = dict(provenance)
        if not redox_input.electron_donor.confirmed or not redox_input.oxidant_source.confirmed:
            return [ValidationIssue("REDOX_INPUT_UNRESOLVED", "BLOCK", "electron donor and oxidant source require confirmation", evidence)]
        if mechanism == "PEROXYGENASE":
            issues = []
            if oxidant not in {"HYDROGEN_PEROXIDE", "ORGANIC_HYDROPEROXIDE", "FATTY_ACID_HYDROPEROXIDE"}:
                issues.append(ValidationIssue("MECHANISM_REDOX_INCONSISTENT", "BLOCK", "peroxygenase requires a compatible peroxide oxidant", evidence))
            if donor not in {"NONE", "NO_DONOR"}:
                issues.append(ValidationIssue("ATYPICAL_REQUIRES_CONFIRMATION", "BLOCK", "peroxygenase with an electron donor needs explicit provenance", evidence))
            return issues
        if mechanism == "CONVENTIONAL_MONOOXYGENASE":
            classical = donor in {"CPR", "FERREDOXIN", "FERREDOXIN_REDUCTASE", "REDOX_PARTNER", "NADPH_REDUCTASE"} and oxidant == "MOLECULAR_OXYGEN"
            if not classical and not (redox_input.peroxide_shunt and oxidant in {"HYDROGEN_PEROXIDE", "ORGANIC_HYDROPEROXIDE"}):
                return [ValidationIssue("MECHANISM_REDOX_INCONSISTENT", "BLOCK", "conventional monooxygenase redox inputs are incompatible", evidence)]
        elif mechanism == "PEROXIDE_METABOLIZING_ATYPICAL":
            if oxidant == "MOLECULAR_OXYGEN" and donor in {"FERREDOXIN", "FERREDOXIN_REDUCTASE", "CPR"}:
                return [ValidationIssue("MECHANISM_REDOX_INCONSISTENT", "BLOCK", "atypical peroxide chemistry cannot silently use the classical O2 cycle", evidence)]
            if oxidant not in {"HYDROGEN_PEROXIDE", "ORGANIC_HYDROPEROXIDE", "FATTY_ACID_HYDROPEROXIDE"}:
                return [ValidationIssue("ATYPICAL_REQUIRES_CONFIRMATION", "BLOCK", "atypical peroxide mechanism needs compatible oxidant provenance", evidence)]
        elif mechanism in {"UNKNOWN", "CUSTOM"} or not mode:
            return [ValidationIssue("REDOX_INPUT_UNRESOLVED", "BLOCK", "mechanism or catalytic mode is unresolved", evidence)]
        return []
