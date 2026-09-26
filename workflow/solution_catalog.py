"""Reviewed chemical properties used by the solution recipe planner.

The records in this module describe chemical identity and approximate physical
properties only.  They never imply that a compatible GROMACS topology exists.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True, slots=True)
class SpeciesRecord:
    """One concrete solvent, protonation state, or ion species."""

    identifier: str
    display_name: str
    molar_mass_g_mol: float | None
    charge_e: int | None
    role: str
    source: str
    confirmed: bool
    density_g_ml: float | None = None
    density_reference_temperature_K: float | None = None
    parameter_status: str = "missing"
    # Stable topology-facing names are kept in the catalog rather than
    # inferred from a user's source file.  They are optional for historical
    # records and populated for canonical solution components below.
    component_id: str | None = None
    molecule_type_name: str | None = None
    residue_name: str | None = None
    # Execution is a reviewed chemical capability, not an identifier check in
    # the builder.  Molecular/polyatomic species are inserted before
    # solvation; monatomic ions are delegated to genion.
    execution_capability: str = "genion"

    @property
    def formal_charge(self) -> int | None:
        """Compatibility spelling used by solution/report integrations."""
        return self.charge_e


@dataclass(frozen=True, slots=True)
class BufferRecord:
    """Ordered protonation forms and aqueous pKa values for a buffer family."""

    identifier: str
    display_name: str
    form_identifiers: tuple[str, ...]
    pka_values: tuple[float, ...]
    pka_reference_temperature_K: float
    source: str
    confirmed: bool


@dataclass(frozen=True, slots=True)
class SaltRecord:
    """Electroneutral salt formula expressed as integer ion stoichiometry."""

    identifier: str
    display_name: str
    stoichiometry: tuple[tuple[str, int], ...]
    source: str
    confirmed: bool


_PUBCHEM = "https://pubchem.ncbi.nlm.nih.gov/compound/"
_GOOD_BUFFERS = "Good et al., Biochemistry 1966, DOI:10.1021/bi00866a011"
_DENSITY_TEMPERATURE_K = 293.15


def _species(
    identifier: str,
    display_name: str,
    molar_mass: float | None,
    charge: int | None,
    role: str,
    source: str,
    *,
    density: float | None = None,
    confirmed: bool = True,
    component_id: str | None = None,
    molecule_type_name: str | None = None,
    residue_name: str | None = None,
    execution_capability: str | None = None,
) -> SpeciesRecord:
    return SpeciesRecord(
        identifier=identifier,
        display_name=display_name,
        molar_mass_g_mol=molar_mass,
        charge_e=charge,
        role=role,
        source=source,
        confirmed=confirmed,
        density_g_ml=density,
        density_reference_temperature_K=_DENSITY_TEMPERATURE_K if density is not None else None,
        component_id=component_id or identifier,
        molecule_type_name=molecule_type_name,
        residue_name=residue_name,
        execution_capability=(
            execution_capability
            or ("pre_solvation_molecular_component"
                if role in {"cosolvent", "polyatomic-ion"} else "genion")
        ),
    )


_SPECIES: Mapping[str, SpeciesRecord] = MappingProxyType({
    # Solvent densities are approximate values near 20 °C and are used only for
    # the initial ideal-mixture count estimate; post-NPT composition is reported.
    "water": _species("water", "Water", 18.01528, 0, "base-solvent", _PUBCHEM + "Water", density=0.9982),
    "DMSO": _species("DMSO", "Dimethyl sulfoxide", 78.13, 0, "cosolvent", _PUBCHEM + "Dimethyl-sulfoxide", density=1.095),
    "ethanol": _species("ethanol", "Ethanol", 46.068, 0, "cosolvent", _PUBCHEM + "Ethanol", density=0.7893),
    "methanol": _species(
        "methanol", "Methanol", 32.042, 0, "cosolvent", _PUBCHEM + "Methanol", density=0.7918,
        component_id="methanol", molecule_type_name="METHANOL", residue_name="MOH",
    ),
    "isopropanol": _species("isopropanol", "2-Propanol", 60.096, 0, "cosolvent", _PUBCHEM + "Isopropyl-alcohol", density=0.7850),
    "acetonitrile": _species("acetonitrile", "Acetonitrile", 41.052, 0, "cosolvent", _PUBCHEM + "Acetonitrile", density=0.7860),
    "acetone": _species("acetone", "Acetone", 58.080, 0, "cosolvent", _PUBCHEM + "Acetone", density=0.7845),
    "glycerol": _species("glycerol", "Glycerol", 92.094, 0, "cosolvent", _PUBCHEM + "Glycerol", density=1.2613),
    "ethylene-glycol": _species("ethylene-glycol", "Ethylene glycol", 62.068, 0, "cosolvent", _PUBCHEM + "Ethylene-glycol", density=1.1132),
    "THF": _species("THF", "Tetrahydrofuran", 72.107, 0, "cosolvent", _PUBCHEM + "Tetrahydrofuran", density=0.8892),
    "DMF": _species("DMF", "N,N-Dimethylformamide", 73.095, 0, "cosolvent", _PUBCHEM + "Dimethylformamide", density=0.9440),

    # Monatomic and polyatomic ions.
    "Na+": _species("Na+", "Sodium ion", 22.98977, 1, "bulk-ion", _PUBCHEM + "Sodium-ion"),
    "K+": _species("K+", "Potassium ion", 39.0983, 1, "bulk-ion", _PUBCHEM + "Potassium-ion"),
    "Cl-": _species("Cl-", "Chloride ion", 35.45, -1, "bulk-ion", _PUBCHEM + "Chloride"),
    "Mg2+": _species("Mg2+", "Magnesium ion", 24.305, 2, "bulk-ion", _PUBCHEM + "Magnesium-ion"),
    "Ca2+": _species("Ca2+", "Calcium ion", 40.078, 2, "bulk-ion", _PUBCHEM + "Calcium-ion"),
    "NH4+": _species("NH4+", "Ammonium", 18.039, 1, "polyatomic-ion", _PUBCHEM + "Ammonium",
                     component_id="ammonium"),
    "acetate-": _species("acetate-", "Acetate", 59.044, -1, "buffer-form", _PUBCHEM + "Acetate"),
    "H2PO4-": _species("H2PO4-", "Dihydrogen phosphate", 96.987, -1, "buffer-form", _PUBCHEM + "Dihydrogen-phosphate"),
    "HPO4^2-": _species("HPO4^2-", "Hydrogen phosphate", 95.979, -2, "buffer-form", _PUBCHEM + "Hydrogen-phosphate"),
    "PO4^3-": _species("PO4^3-", "Phosphate", 94.971, -3, "buffer-form", _PUBCHEM + "Phosphate"),
    "HCO3-": _species("HCO3-", "Bicarbonate", 61.016, -1, "buffer-form", _PUBCHEM + "Bicarbonate"),
    "CO3^2-": _species("CO3^2-", "Carbonate", 60.008, -2, "buffer-form", _PUBCHEM + "Carbonate"),

    # Additional ordered buffer protonation forms.
    "HTris+": _species(
        "HTris+", "Protonated Tris", 122.143, 1, "polyatomic-ion", _PUBCHEM + "Tris-buffer",
        component_id="tris_protonated", molecule_type_name="TRIS_H", residue_name="TRH",
    ),
    "Tris": _species("Tris", "Tris", 121.135, 0, "buffer-form", _PUBCHEM + "Tris-buffer"),
    "HEPESH": _species("HEPESH", "Protonated HEPES", 238.301, 0, "buffer-form", _PUBCHEM + "Hepes"),
    "HEPES-": _species("HEPES-", "Deprotonated HEPES", 237.293, -1, "buffer-form", _PUBCHEM + "Hepes"),
    "MESH": _species("MESH", "Protonated MES", 195.240, 0, "buffer-form", _PUBCHEM + "MES"),
    "MES-": _species("MES-", "Deprotonated MES", 194.232, -1, "buffer-form", _PUBCHEM + "MES"),
    "MOPSH": _species("MOPSH", "Protonated MOPS", 209.260, 0, "buffer-form", _PUBCHEM + "MOPS"),
    "MOPS-": _species("MOPS-", "Deprotonated MOPS", 208.252, -1, "buffer-form", _PUBCHEM + "MOPS"),
    "H3PO4": _species("H3PO4", "Phosphoric acid", 97.995, 0, "buffer-form", _PUBCHEM + "Phosphoric-acid"),
    "acetic-acid": _species("acetic-acid", "Acetic acid", 60.052, 0, "buffer-form", _PUBCHEM + "Acetic-acid"),
    "citric-acid": _species("citric-acid", "Citric acid", 192.124, 0, "buffer-form", _PUBCHEM + "Citric-acid"),
    "dihydrogen-citrate-": _species("dihydrogen-citrate-", "Dihydrogen citrate", 191.116, -1, "buffer-form", _PUBCHEM + "Dihydrogen-citrate"),
    "hydrogen-citrate^2-": _species("hydrogen-citrate^2-", "Hydrogen citrate", 190.108, -2, "buffer-form", _PUBCHEM + "Hydrogen-citrate"),
    "citrate^3-": _species("citrate^3-", "Citrate", 189.100, -3, "buffer-form", _PUBCHEM + "Citrate"),
    "carbonic-acid": _species("carbonic-acid", "Carbonic acid", 62.024, 0, "buffer-form", _PUBCHEM + "Carbonic-acid"),
})


_BUFFERS: Mapping[str, BufferRecord] = MappingProxyType({
    "Tris": BufferRecord("Tris", "Tris", ("HTris+", "Tris"), (8.06,), 298.15, _PUBCHEM + "Tris-buffer", True),
    "HEPES": BufferRecord("HEPES", "HEPES", ("HEPESH", "HEPES-"), (7.55,), 293.15, _GOOD_BUFFERS, True),
    "MES": BufferRecord("MES", "MES", ("MESH", "MES-"), (6.15,), 293.15, _GOOD_BUFFERS, True),
    "MOPS": BufferRecord("MOPS", "MOPS", ("MOPSH", "MOPS-"), (7.20,), 293.15, _GOOD_BUFFERS, True),
    "phosphate": BufferRecord("phosphate", "Phosphate", ("H3PO4", "H2PO4-", "HPO4^2-", "PO4^3-"), (2.15, 7.20, 12.35), 298.15, _PUBCHEM + "Phosphoric-acid", True),
    "acetate": BufferRecord("acetate", "Acetate", ("acetic-acid", "acetate-"), (4.76,), 298.15, _PUBCHEM + "Acetic-acid", True),
    "citrate": BufferRecord("citrate", "Citrate", ("citric-acid", "dihydrogen-citrate-", "hydrogen-citrate^2-", "citrate^3-"), (3.13, 4.76, 6.40), 298.15, _PUBCHEM + "Citric-acid", True),
    "carbonate": BufferRecord("carbonate", "Carbonate", ("carbonic-acid", "HCO3-", "CO3^2-"), (6.35, 10.33), 298.15, _PUBCHEM + "Carbonic-acid", True),
})


_SALTS: Mapping[str, SaltRecord] = MappingProxyType({
    "NaCl": SaltRecord("NaCl", "Sodium chloride", (("Na+", 1), ("Cl-", 1)), _PUBCHEM + "Sodium-chloride", True),
    "KCl": SaltRecord("KCl", "Potassium chloride", (("K+", 1), ("Cl-", 1)), _PUBCHEM + "Potassium-chloride", True),
    "MgCl2": SaltRecord("MgCl2", "Magnesium chloride", (("Mg2+", 1), ("Cl-", 2)), _PUBCHEM + "Magnesium-chloride", True),
    "CaCl2": SaltRecord("CaCl2", "Calcium chloride", (("Ca2+", 1), ("Cl-", 2)), _PUBCHEM + "Calcium-chloride", True),
    "NH4Cl": SaltRecord("NH4Cl", "Ammonium chloride", (("NH4+", 1), ("Cl-", 1)), _PUBCHEM + "Ammonium-chloride", True),
    "Tris-HCl": SaltRecord("Tris-HCl", "Tris hydrochloride (fixed protonated Tris)", (("HTris+", 1), ("Cl-", 1)), _PUBCHEM + "Tris-buffer", True),
    "NaH2PO4": SaltRecord("NaH2PO4", "Sodium dihydrogen phosphate", (("Na+", 1), ("H2PO4-", 1)), _PUBCHEM + "Monosodium-phosphate", True),
    "Na2HPO4": SaltRecord("Na2HPO4", "Disodium hydrogen phosphate", (("Na+", 2), ("HPO4^2-", 1)), _PUBCHEM + "Disodium-phosphate", True),
    "KH2PO4": SaltRecord("KH2PO4", "Potassium dihydrogen phosphate", (("K+", 1), ("H2PO4-", 1)), _PUBCHEM + "Monopotassium-phosphate", True),
    "K2HPO4": SaltRecord("K2HPO4", "Dipotassium hydrogen phosphate", (("K+", 2), ("HPO4^2-", 1)), _PUBCHEM + "Dipotassium-phosphate", True),
})


def _validate_catalog() -> None:
    for key, record in _SPECIES.items():
        if key != record.identifier:
            raise RuntimeError(f"Species catalog key mismatch: {key!r}")
    for key, record in _BUFFERS.items():
        if key != record.identifier or len(record.form_identifiers) != len(record.pka_values) + 1:
            raise RuntimeError(f"Invalid buffer catalog record: {key!r}")
        if any(left >= right for left, right in zip(record.pka_values, record.pka_values[1:])):
            raise RuntimeError(f"Buffer pKa values must be strictly increasing: {key!r}")
        if any(form not in _SPECIES for form in record.form_identifiers):
            raise RuntimeError(f"Buffer catalog references an unknown form: {key!r}")
    for key, record in _SALTS.items():
        if key != record.identifier or not record.stoichiometry:
            raise RuntimeError(f"Invalid salt catalog record: {key!r}")
        charge = 0
        seen: set[str] = set()
        for species_id, coefficient in record.stoichiometry:
            species = _SPECIES.get(species_id)
            if species is None or species.charge_e is None or coefficient <= 0 or species_id in seen:
                raise RuntimeError(f"Invalid salt stoichiometry: {key!r}")
            seen.add(species_id)
            charge += species.charge_e * coefficient
        if charge:
            raise RuntimeError(f"Salt catalog record is not charge-balanced: {key!r}")


_validate_catalog()


def species_record(identifier: str) -> SpeciesRecord | None:
    """Return an exact-match species record, or ``None`` when it is unknown."""

    return _SPECIES.get(str(identifier))


def buffer_record(identifier: str) -> BufferRecord | None:
    """Return an exact-match buffer record, or ``None`` when it is unknown."""

    return _BUFFERS.get(str(identifier))


def salt_record(identifier: str) -> SaltRecord | None:
    """Return an exact-match salt record, or ``None`` when it is unknown."""

    return _SALTS.get(str(identifier))


__all__ = [
    "BufferRecord",
    "SaltRecord",
    "SpeciesRecord",
    "buffer_record",
    "salt_record",
    "species_record",
]
