"""P450 preset merge and chemical-state parameter routing guards."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Mapping

@dataclass(frozen=True)
class RoutingIssue:
    code: str
    message: str
    evidence: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "evidence": dict(self.evidence)}

class PresetMergeValidator:
    @staticmethod
    def merge(confirmed: Mapping[str, Any], preset: Mapping[str, Any]) -> tuple[dict[str, Any], list[RoutingIssue]]:
        result = dict(confirmed)
        issues: list[RoutingIssue] = []
        protected = {"catalytic_state", "oxidation_state", "spin_state", "multiplicity", "coordination_number", "protonation", "redox"}
        for key, value in preset.items():
            if key in protected and key in confirmed and confirmed[key] not in (None, "", "UNRESOLVED", "unconfirmed") and confirmed[key] != value:
                issues.append(RoutingIssue("PRESET_OVERRIDE_CONFLICT", f"preset cannot override confirmed {key}", {"field": key, "confirmed": confirmed[key], "preset": value}))
                continue
            result.setdefault(key, value)
        return result, issues

class ParameterRoutingValidator:
    @staticmethod
    def route(chemistry: Mapping[str, Any], templates: Mapping[str, Mapping[str, Any]]) -> tuple[str | None, list[RoutingIssue]]:
        state = str(chemistry.get("catalytic_state") or "").upper()
        coordination = chemistry.get("coordination_number")
        proximal = str(chemistry.get("proximal_ligand") or "").lower()
        provenance = str(chemistry.get("parameter_source") or "").strip()
        issues: list[RoutingIssue] = []
        if not state or not coordination or proximal not in {"cysteinate", "cysteine-thiolate", "cym"} or not provenance:
            return None, [RoutingIssue("FAMILY_STATE_COUPLING_ERROR", "chemical state, coordination, proximal ligand and provenance are required", dict(chemistry))]
        for name, template in templates.items():
            if str(template.get("state", "")).upper() == state and template.get("coordination_number") == coordination and str(template.get("proximal_ligand", "")).lower() == proximal:
                return name, []
        return None, [RoutingIssue("FAMILY_STATE_COUPLING_ERROR", "no validated parameter template matches chemical state", {"state": state, "coordination_number": coordination, "proximal_ligand": proximal})]
