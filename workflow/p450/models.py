"""Serializable P450 redox and catalytic-state models."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping


def _required(value: Any, name: str) -> str:
    value = str(value or "").strip()
    if not value:
        raise ValueError(f"{name} is required")
    return value


@dataclass(frozen=True)
class P450ElectronDonorModel:
    kind: str
    name: str | None = None
    provenance: str | None = None
    confirmed: bool = False

    def __post_init__(self) -> None:
        _required(self.kind, "electron donor kind")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "P450ElectronDonorModel":
        return cls(**{key: value[key] for key in ("kind", "name", "provenance", "confirmed") if key in value})


@dataclass(frozen=True)
class P450OxidantSourceModel:
    kind: str
    name: str | None = None
    provenance: str | None = None
    confirmed: bool = False

    def __post_init__(self) -> None:
        _required(self.kind, "oxidant source kind")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "P450OxidantSourceModel":
        return cls(**{key: value[key] for key in ("kind", "name", "provenance", "confirmed") if key in value})


@dataclass(frozen=True)
class P450RedoxInputModel:
    electron_donor: P450ElectronDonorModel
    oxidant_source: P450OxidantSourceModel
    peroxide_shunt: bool = False
    provenance: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "electron_donor": self.electron_donor.to_dict(),
            "oxidant_source": self.oxidant_source.to_dict(),
            "peroxide_shunt": self.peroxide_shunt,
            "provenance": self.provenance,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "P450RedoxInputModel":
        legacy = str(value.get("electron_source_model") or "")
        donor = value.get("electron_donor")
        oxidant = value.get("oxidant_source")
        if legacy == "H2O2_PTYPE_PEROXYGENASE":
            donor = {"kind": "NONE", "name": "none", "confirmed": True}
            oxidant = {"kind": "HYDROGEN_PEROXIDE", "name": "H2O2", "confirmed": True}
        if not isinstance(donor, Mapping) or not isinstance(oxidant, Mapping):
            raise ValueError("electron_donor and oxidant_source are required")
        return cls(
            P450ElectronDonorModel.from_dict(donor),
            P450OxidantSourceModel.from_dict(oxidant),
            bool(value.get("peroxide_shunt", False)),
            value.get("provenance"),
        )


@dataclass(frozen=True)
class P450CatalyticState:
    state: str
    oxidation_state: str | None = None
    spin_state: str | None = None
    multiplicity: int | None = None
    coordination_number: int | None = None
    proximal_ligand: str | None = None
    distal_ligand: str | None = None
    reactive_oxygen_species: str | None = None
    oxygen_protonation_state: str | None = None
    parameter_source: str | None = None
    validated: bool = False
    electronic_state: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "P450CatalyticState":
        fields = cls.__dataclass_fields__
        return cls(**{key: value[key] for key in fields if key in value})
