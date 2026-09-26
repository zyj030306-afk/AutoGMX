from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pytest

from workflow.scientific_identity import (
    IDENTITY_DIFFERENT,
    IDENTITY_MATCH,
    IDENTITY_UNRESOLVED,
    compare_scientific_identities,
    md_input_scientific_identity,
    p450_identity_digest,
    p450_identity_projection,
    p450_projection_digest,
    system_scientific_identity,
    topology_scientific_identity,
    validate_scientific_identity,
)
from workflow.p450.models import (
    P450CatalyticState,
    P450ElectronDonorModel,
    P450OxidantSourceModel,
    P450RedoxInputModel,
)


def _p450_config(tmp_path: Path) -> dict[str, object]:
    template = tmp_path / "heme-template.ff"
    template.write_text("validated-template-v1\n", encoding="utf-8")
    return {
        "p450": {
            "mechanistic_class": "CONVENTIONAL_MONOOXYGENASE",
            "catalytic_mode": "FIXED_STATE",
            "redox": {
                "electron_donor": {
                    "kind": "CPR", "name": "CPR", "confirmed": True,
                    "provenance": "reviewed donor assignment",
                },
                "oxidant_source": {
                    "kind": "MOLECULAR_OXYGEN", "name": "O2", "confirmed": True,
                    "provenance": "reviewed oxidant assignment",
                },
                "peroxide_shunt": False,
                "provenance": "review-001",
            },
            "catalytic_state": {
                "state": "FERRIC_RESTING", "oxidation_state": "Fe3+",
                "spin_state": "high", "multiplicity": 6,
                "coordination_number": 5, "proximal_ligand": "cysteinate",
                "distal_ligand": "water", "reactive_oxygen_species": None,
                "oxygen_protonation_state": None,
                "parameter_source": "validated-template", "validated": True,
                "electronic_state": "S=5/2",
            },
            "parameter_source": "reviewed-template",
            "template_directory": str(template),
            "qm": {"input": str(template)},
        },
    }


def test_projection_contains_canonical_redox_state_and_file_fingerprint(tmp_path):
    projection = p450_identity_projection(_p450_config(tmp_path))
    assert projection["mechanistic_class"] == "CONVENTIONAL_MONOOXYGENASE"
    assert projection["redox"]["electron_donor"]["kind"] == "CPR"
    assert projection["redox"]["oxidant_source"]["kind"] == "MOLECULAR_OXYGEN"
    assert projection["catalytic_state"]["state"] == "FERRIC_RESTING"
    assert projection["parameter_sources"][0]["sha256"]


def test_projection_is_deterministic_and_digest_changes_when_file_changes(tmp_path):
    config = _p450_config(tmp_path)
    first = p450_identity_digest(config)
    Path(config["p450"]["template_directory"]).write_text("template-v2\n", encoding="utf-8")
    assert p450_identity_digest(config) != first


def test_template_directory_contents_change_digest(tmp_path):
    config = _p450_config(tmp_path)
    template_directory = tmp_path / "reviewed-template"
    template_directory.mkdir()
    template_file = template_directory / "heme.rtp"
    template_file.write_text("template-v1\n", encoding="utf-8")
    config["p450"]["template_directory"] = str(template_directory)
    first = p450_identity_digest(config)
    template_file.write_text("template-v2\n", encoding="utf-8")
    assert p450_identity_digest(config) != first


def test_slash_metadata_and_explicit_none_are_preserved_and_identity_relevant(tmp_path):
    first_config = _p450_config(tmp_path)
    first_config["p450"]["route_id"] = "review/alpha"
    first_config["p450"]["parameter_provenance"] = {
        "doi": "10.1000/alpha", "basis_set": None,
    }
    projection = p450_identity_projection(first_config)
    assert projection["route_id"] == "review/alpha"
    assert projection["parameter_provenance"] == {
        "basis_set": None, "doi": "10.1000/alpha",
    }
    changed_doi = deepcopy(first_config)
    changed_doi["p450"]["parameter_provenance"]["doi"] = "10.1000/beta"
    assert p450_identity_digest(first_config) != p450_identity_digest(changed_doi)

    changed_route = deepcopy(first_config)
    changed_route["p450"]["route_id"] = "review/beta"
    assert p450_identity_digest(first_config) != p450_identity_digest(changed_route)


def test_malformed_p450_mapping_returns_normalization_error():
    projection = p450_identity_projection({"p450": {"redox": "malformed"}})
    assert projection["normalization_error"]


def test_missing_p450_mapping_returns_explicit_unconfigured_projection():
    projection = p450_identity_projection({})
    assert projection["configured"] is False


def test_unknown_p450_identity_fails_closed_as_unresolved_difference():
    unknown_identity = topology_scientific_identity({"p450": {"mechanistic_class": "UNKNOWN"}})
    assert compare_scientific_identities(unknown_identity, unknown_identity) == IDENTITY_UNRESOLVED


def _stage_identities(config):
    topology = topology_scientific_identity(config)
    system = system_scientific_identity(config, topology_identity=topology)
    md = md_input_scientific_identity(
        config, topology_identity=topology, system_identity=system,
    )
    return topology, system, md


def test_identical_validated_config_matches_at_every_stage(tmp_path):
    config = _p450_config(tmp_path)
    first = _stage_identities(config)
    second = _stage_identities(deepcopy(config))
    assert [compare_scientific_identities(left, right) for left, right in zip(first, second)] == [
        IDENTITY_MATCH, IDENTITY_MATCH, IDENTITY_MATCH,
    ]


@pytest.mark.parametrize(
    "mutation",
    [
        lambda p450: p450["redox"]["electron_donor"].update(name="alternate-CPR"),
        lambda p450: p450["catalytic_state"].update(spin_state="intermediate"),
        lambda p450: p450["redox"].update(provenance="review-002"),
        lambda p450: p450.update(parameter_provenance={"doi": "10.0000/review-2"}),
    ],
)
def test_canonical_p450_field_changes_flow_through_all_stage_digests(tmp_path, mutation):
    config = _p450_config(tmp_path)
    before = _stage_identities(config)
    changed = deepcopy(config)
    mutation(changed["p450"])
    after = _stage_identities(changed)
    assert [compare_scientific_identities(left, right) for left, right in zip(before, after)] == [
        IDENTITY_DIFFERENT, IDENTITY_DIFFERENT, IDENTITY_DIFFERENT,
    ]


def test_qm_file_change_flows_through_all_stage_digests(tmp_path):
    config = _p450_config(tmp_path)
    qm_input = tmp_path / "heme-qm.inp"
    qm_input.write_text("charge=0\n", encoding="utf-8")
    config["p450"]["qm"] = {"input": str(qm_input)}
    before = _stage_identities(config)
    qm_input.write_text("charge=-1\n", encoding="utf-8")
    after = _stage_identities(config)
    assert [left["digest"] != right["digest"] for left, right in zip(before, after)] == [
        True, True, True,
    ]


def test_legacy_electron_source_is_projected_only_as_canonical_redox(tmp_path):
    config = _p450_config(tmp_path)
    config["p450"]["mechanistic_class"] = "PEROXYGENASE"
    config["p450"]["redox"] = {"electron_source_model": "H2O2_PTYPE_PEROXYGENASE"}
    projection = p450_identity_projection(config)
    assert projection["redox"]["electron_donor"]["kind"] == "NONE"
    assert projection["redox"]["oxidant_source"]["kind"] == "HYDROGEN_PEROXIDE"
    assert "electron_source_model" not in projection["redox"]


def test_supplied_stage_identity_carries_p450_projection_without_config_fallback(tmp_path):
    source = _p450_config(tmp_path)
    topology = topology_scientific_identity(source)
    current = {"p450": {"mechanistic_class": "UNKNOWN"}}
    system = system_scientific_identity(current, topology_identity=topology)
    md = md_input_scientific_identity(
        current, topology_identity=topology, system_identity=system,
    )
    expected_projection = topology["payload"]["p450"]
    expected_digest = topology["payload"]["p450_identity_digest"]
    for identity in (system, md):
        assert identity["payload"]["p450"] == expected_projection
        assert identity["payload"]["p450_identity_digest"] == expected_digest
        assert compare_scientific_identities(identity, identity) == IDENTITY_MATCH


def test_missing_p450_preserves_valid_legacy_identity():
    identity = topology_scientific_identity({})
    assert identity["payload"]["p450"] == {"configured": False, "fields": {}}
    assert compare_scientific_identities(identity, identity) == IDENTITY_MATCH


def _resign(identity):
    unsigned = {
        "schema_version": identity["schema_version"],
        "stage": identity["stage"],
        "payload": identity["payload"],
    }
    encoded = json.dumps(
        unsigned, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str,
    )
    identity["digest"] = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    return identity


def test_unknown_catalytic_mode_is_validly_digested_but_unresolved(tmp_path):
    config = _p450_config(tmp_path)
    config["p450"]["catalytic_mode"] = "UNKNOWN"
    identity = topology_scientific_identity(config)
    assert identity["payload"]["p450"]["normalization_error"]
    assert compare_scientific_identities(identity, identity) == IDENTITY_UNRESOLVED


def test_tampered_upstream_p450_is_not_resigned_as_reusable(tmp_path):
    config = _p450_config(tmp_path)
    topology = topology_scientific_identity(config)
    tampered = deepcopy(topology)
    tampered["payload"]["p450"]["redox"]["electron_donor"]["name"] = "tampered"
    downstream = system_scientific_identity(config, topology_identity=tampered)
    assert downstream["payload"]["p450"]["normalization_error"]
    assert validate_scientific_identity(downstream) == (False, IDENTITY_UNRESOLVED)


@pytest.mark.parametrize("malformed", [[], "not-a-projection", 17])
def test_digest_valid_nonmapping_p450_payload_is_unresolved(tmp_path, malformed):
    identity = topology_scientific_identity(_p450_config(tmp_path))
    identity["payload"]["p450"] = malformed
    identity["payload"]["p450_identity_digest"] = hashlib.sha256(
        json.dumps(malformed, separators=(",", ":")).encode("utf-8"),
    ).hexdigest()
    _resign(identity)
    assert validate_scientific_identity(identity) == (False, IDENTITY_UNRESOLVED)


def test_inconsistent_embedded_p450_digest_is_unresolved_and_propagates(tmp_path):
    config = _p450_config(tmp_path)
    topology = topology_scientific_identity(config)
    topology["payload"]["p450_identity_digest"] = "0" * 64
    _resign(topology)
    assert validate_scientific_identity(topology) == (False, IDENTITY_UNRESOLVED)
    system = system_scientific_identity(config, topology_identity=topology)
    assert validate_scientific_identity(system) == (False, IDENTITY_UNRESOLVED)


def test_resigned_contradictory_unconfigured_projection_is_unresolved():
    identity = topology_scientific_identity({})
    projection = identity["payload"]["p450"]
    projection.update({
        "normalization_error": "forged unresolved state",
        "mechanistic_class": "UNKNOWN",
    })
    identity["payload"]["p450_identity_digest"] = p450_projection_digest(projection)
    _resign(identity)
    assert validate_scientific_identity(identity) == (False, IDENTITY_UNRESOLVED)


def test_resigned_semantically_incompatible_p450_is_unresolved_and_propagates(tmp_path):
    config = _p450_config(tmp_path)
    topology = topology_scientific_identity(config)
    projection = topology["payload"]["p450"]
    projection["mechanistic_class"] = "PEROXYGENASE"
    topology["payload"]["p450_identity_digest"] = p450_projection_digest(projection)
    _resign(topology)
    assert validate_scientific_identity(topology) == (False, IDENTITY_UNRESOLVED)
    system = system_scientific_identity(config, topology_identity=topology)
    assert validate_scientific_identity(system) == (False, IDENTITY_UNRESOLVED)


def test_qm_input_output_roles_are_identity_relevant(tmp_path):
    config = _p450_config(tmp_path)
    qm_input = tmp_path / "qm-input.inp"
    qm_output = tmp_path / "qm-output.out"
    qm_input.write_text("input\n", encoding="utf-8")
    qm_output.write_text("output\n", encoding="utf-8")
    config["p450"]["qm"] = {"input": str(qm_input), "output": str(qm_output)}
    swapped = deepcopy(config)
    swapped["p450"]["qm"] = {"input": str(qm_output), "output": str(qm_input)}
    assert p450_identity_projection(config)["parameter_sources"] == p450_identity_projection(swapped)["parameter_sources"]
    assert p450_identity_digest(config) != p450_identity_digest(swapped)


def test_qm_basis_file_is_role_fingerprinted_and_content_sensitive(tmp_path):
    config = _p450_config(tmp_path)
    basis = tmp_path / "BASIS_MOLOPT"
    basis.write_text("basis-v1\n", encoding="utf-8")
    config["p450"]["qm"] = {"basis_file": str(basis)}
    projection = p450_identity_projection(config)
    assert any(row["role"] == "qm.basis_file" for row in projection["parameter_source_roles"])
    first = p450_identity_digest(config)
    basis.write_text("basis-v2\n", encoding="utf-8")
    assert p450_identity_digest(config) != first


def test_parameter_provenance_source_file_is_role_fingerprinted(tmp_path):
    config = _p450_config(tmp_path)
    first_source = tmp_path / "source-a.json"
    second_source = tmp_path / "source-b.json"
    first_source.write_text('{"source":"a"}\n', encoding="utf-8")
    second_source.write_text('{"source":"b"}\n', encoding="utf-8")
    config["p450"]["parameter_provenance"] = {
        "review": "approved", "source_file": str(first_source),
    }
    first_projection = p450_identity_projection(config)
    assert first_projection["parameter_provenance"] == {"review": "approved"}
    assert any(
        row["role"] == "parameter_provenance.source_file"
        for row in first_projection["parameter_source_roles"]
    )
    changed = deepcopy(config)
    changed["p450"]["parameter_provenance"]["source_file"] = str(second_source)
    assert p450_identity_digest(config) != p450_identity_digest(changed)


def test_supplied_topology_keeps_chemistry_but_current_system_evidence_changes_digest(tmp_path):
    source = _p450_config(tmp_path)
    topology = topology_scientific_identity(source)
    first = deepcopy(source)
    first["p450"]["route_evidence"] = {"status": "PASS", "review": "assembly-v1"}
    second = deepcopy(first)
    second["p450"]["route_evidence"]["review"] = "assembly-v2"
    first_system = system_scientific_identity(first, topology_identity=topology)
    second_system = system_scientific_identity(second, topology_identity=topology)
    assert first_system["payload"]["p450"]["mechanistic_class"] == topology["payload"]["p450"]["mechanistic_class"]
    assert first_system["digest"] != second_system["digest"]


def test_supplied_system_keeps_ancestry_but_current_qmmm_controls_change_md_digest(tmp_path):
    source = _p450_config(tmp_path)
    source["p450"]["qmmm"] = {"qm_charge": 0, "qm_method": "PBE"}
    topology = topology_scientific_identity(source)
    system = system_scientific_identity(source, topology_identity=topology)
    changed = deepcopy(source)
    changed["p450"]["qmmm"]["qm_charge"] = -1
    first_md = md_input_scientific_identity(
        source, topology_identity=topology, system_identity=system,
    )
    changed_md = md_input_scientific_identity(
        changed, topology_identity=topology, system_identity=system,
    )
    assert first_md["digest"] != changed_md["digest"]


def test_system_only_md_override_uses_supplied_system_topology_ancestry(tmp_path):
    source = _p450_config(tmp_path)
    topology = topology_scientific_identity(source)
    system = system_scientific_identity(source, topology_identity=topology)
    current = deepcopy(source)
    current["p450"]["redox"]["electron_donor"]["name"] = "current-config"
    md = md_input_scientific_identity(current, system_identity=system)
    assert md["payload"]["topology_identity"] == system["payload"]["topology_identity"]


def test_inconsistent_explicit_system_and_topology_ancestry_is_unresolved(tmp_path):
    source = _p450_config(tmp_path)
    topology = topology_scientific_identity(source)
    system = system_scientific_identity(source, topology_identity=topology)
    changed = deepcopy(source)
    changed["p450"]["redox"]["electron_donor"]["name"] = "different-topology"
    other_topology = topology_scientific_identity(changed)
    md = md_input_scientific_identity(
        source, topology_identity=other_topology, system_identity=system,
    )
    assert md["payload"]["ancestry_error"]
    assert validate_scientific_identity(md) == (False, IDENTITY_UNRESOLVED)


def test_valid_system_cannot_mask_tampered_explicit_topology(tmp_path):
    config = _p450_config(tmp_path)
    topology = topology_scientific_identity(config)
    system = system_scientific_identity(config, topology_identity=topology)
    tampered_topology = deepcopy(topology)
    tampered_topology["payload"]["p450"]["mechanistic_class"] = "UNKNOWN"
    # Keep the old outer digest so its ancestry label still equals the system's
    # recorded topology digest; validation must inspect the supplied record.
    md = md_input_scientific_identity(
        config,
        topology_identity=tampered_topology,
        system_identity=system,
    )
    assert md["payload"]["p450"]["normalization_error"]
    assert validate_scientific_identity(md) == (False, IDENTITY_UNRESOLVED)


def test_supported_model_shapes_filter_credentials_and_process_state(tmp_path):
    config = _p450_config(tmp_path)
    config["p450"]["redox"] = P450RedoxInputModel(
        P450ElectronDonorModel(
            "CPR", provenance={"note": "safe", "api_key": "donor-secret"},
            confirmed=True,
        ),
        P450OxidantSourceModel(
            "MOLECULAR_OXYGEN",
            provenance={"note": "safe", "process_id": 1234},
            confirmed=True,
        ),
        provenance={"lab": "safe", "token": "redox-secret"},
    )
    config["p450"]["catalytic_state"] = P450CatalyticState(
        "FERRIC_RESTING", "Fe3+", "high", 6, 5, "cysteinate", "water",
        None, None, {"citation": "safe", "secret": "state-secret"}, True,
        "S=5/2",
    )
    config["p450"]["qmmm"] = {
        "qm_charge": 0, "api_key": "qmmm-secret", "process": {"pid": 99},
    }
    projection = p450_identity_projection(config)
    serialized = json.dumps(projection, sort_keys=True)
    assert all(key not in serialized for key in (
        "api_key", "token", "secret", "process_id", "process", "pid",
        "donor-secret", "redox-secret", "state-secret", "qmmm-secret",
    ))

    secrets_changed = deepcopy(config)
    secrets_changed["p450"]["redox"].electron_donor.provenance["api_key"] = "changed"
    secrets_changed["p450"]["qmmm"]["api_key"] = "changed"
    assert p450_identity_digest(config) == p450_identity_digest(secrets_changed)

    safe_changed = deepcopy(config)
    safe_changed["p450"]["redox"].electron_donor.provenance["note"] = "changed"
    assert p450_identity_digest(config) != p450_identity_digest(safe_changed)
    assert p450_projection_digest(projection)
