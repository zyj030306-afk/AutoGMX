"""L3 (V4 spec sections 6-12, 76): real Open Babel candidate -> real RDKit state.

Open Babel generates the target-pH candidate structure and its canonical
SMILES; RDKit validates and canonicalizes that same candidate.  Nothing here is
mocked: both tools must actually be installed, otherwise the test skips.
"""
import shutil
import sys
from pathlib import Path

import pytest

from workflow.errors import ConfigurationError
from workflow.ligand_state_resolver import (
    rdkit_available, resolve_state_from_canonical_smiles, state_provenance,
)
from workflow.ligand import _canonical_smiles_from_output
from workflow.runner import CommandRunner


def _find_obabel() -> str | None:
    found = shutil.which("obabel")
    if found:
        return found
    candidates = [
        Path(r"C:\Program Files\OpenBabel-3.1.1\obabel.exe"),
        Path(r"C:\Program Files (x86)\OpenBabel-3.1.1\obabel.exe"),
        Path("/usr/bin/obabel"),
        Path("/usr/local/bin/obabel"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


OBABEL = _find_obabel()

pytestmark = pytest.mark.skipif(
    not rdkit_available() or OBABEL is None,
    reason="needs RDKit and the Open Babel command line; chemistry cannot be verified without both",
)


def _runner(tmp_path) -> CommandRunner:
    return CommandRunner(tmp_path / "logs")


def _obabel(runner, tmp_path, argv, *, inputs=()):
    result = runner.run(
        [OBABEL, *argv], cwd=tmp_path,
        required_inputs=inputs, allow_failure=True,
    )
    return result


@pytest.mark.parametrize("smiles,expected_charge,expected_electrons", [
    ("CC(=O)[O-]", -1, 32),          # closed-shell anion
    ("C[NH3+]", 1, 18),              # closed-shell cation
    ("CO", 0, 18),                   # neutral closed shell
])
def test_openbabel_candidate_survives_round_trip_into_rdkit(
    tmp_path, smiles, expected_charge, expected_electrons,
):
    runner = _runner(tmp_path)
    mol2 = tmp_path / "candidate.mol2"
    conversion = _obabel(runner, tmp_path, [f"-:{smiles}", "-O", mol2.name, "--gen3d"])
    assert mol2.is_file(), conversion.stderr

    canonical = _obabel(runner, tmp_path, [mol2.name, "-ocan"], inputs=[mol2])
    assert canonical.returncode == 0, canonical.stderr
    candidate_smiles = _canonical_smiles_from_output(canonical.stdout)
    assert candidate_smiles, canonical.stdout

    state, decision = resolve_state_from_canonical_smiles(
        candidate_smiles, state_id="candidate", target_ph=7.4, resolution_mode="auto",
        source_identity="candidate.mol2",
    )
    assert state.net_formal_charge == expected_charge
    assert state.electron_count == expected_electrons
    assert state.canonical_smiles == candidate_smiles
    assert decision.status == "READY"


def test_openbabel_perceives_a_hand_written_radical_and_rdkit_blocks_it(tmp_path):
    """A structure whose perception yields a radical must not be auto-approved.

    This is the real behaviour that a partial-charge sum would hide: the
    electron count is odd and RDKit encodes the unpaired electron.
    """
    runner = _runner(tmp_path)
    mol2 = tmp_path / "radical.mol2"
    mol2.write_text(
        "@<TRIPOS>MOLECULE\nRADICAL\n7 6 1 0 0\nSMALL\nUSER_CHARGES\n\n"
        "@<TRIPOS>ATOM\n"
        "1 C1 -1.2000 0.0000 0.0000 C.2 1 RAD -0.1000\n"
        "2 O1 0.0000 0.0000 0.0000 O.2 1 RAD -0.8000\n"
        "3 O2 -1.9000 1.1000 0.0000 O.3 1 RAD -0.7000\n"
        "4 C2 -1.9000 -1.2000 0.0000 C.3 1 RAD -0.1000\n"
        "5 H1 -2.9000 -1.0000 0.0000 H 1 RAD 0.1000\n"
        "6 H2 -1.6000 -2.1000 0.0000 H 1 RAD 0.1000\n"
        "7 H3 -1.6000 2.0000 0.0000 H 1 RAD 0.4000\n"
        "@<TRIPOS>BOND\n1 1 2 2\n2 1 3 1\n3 1 4 1\n4 4 5 1\n5 4 6 1\n6 3 7 1\n",
        encoding="utf-8",
    )
    canonical = _obabel(runner, tmp_path, [mol2.name, "-ocan"], inputs=[mol2])
    candidate_smiles = _canonical_smiles_from_output(canonical.stdout)
    assert candidate_smiles

    state, decision = resolve_state_from_canonical_smiles(
        candidate_smiles, state_id="radical", target_ph=7.4, resolution_mode="auto",
    )
    assert state.radical_electrons >= 1
    assert state.electron_count % 2 == 1
    assert decision.status == "BLOCKED"
    assert decision.reason_code in {"OPEN_SHELL_CANDIDATE", "ODD_ELECTRON_COUNT"}


def test_openbabel_failure_is_not_silently_upgraded_to_a_state(tmp_path):
    runner = _runner(tmp_path)
    missing = tmp_path / "not-a-molecule.mol2"
    missing.write_text("this is not a MOL2 file\n", encoding="utf-8")
    canonical = _obabel(runner, tmp_path, [missing.name, "-ocan"], inputs=[missing])
    candidate_smiles = _canonical_smiles_from_output(canonical.stdout)
    if canonical.returncode != 0 or not candidate_smiles:
        with pytest.raises(ConfigurationError, match="LIGAND_STATE_CANDIDATE_MISSING|CANONICAL_GRAPH"):
            resolve_state_from_canonical_smiles(
                candidate_smiles or "", state_id="x", target_ph=7.4, resolution_mode="auto",
            )


def test_provenance_records_the_openbabel_candidate_source(tmp_path):
    runner = _runner(tmp_path)
    mol2 = tmp_path / "candidate.mol2"
    _obabel(runner, tmp_path, ["-:C[NH3+]", "-O", mol2.name, "--gen3d"])
    canonical = _obabel(runner, tmp_path, [mol2.name, "-ocan"], inputs=[mol2])
    state, _ = resolve_state_from_canonical_smiles(
        _canonical_smiles_from_output(canonical.stdout),
        state_id="candidate", target_ph=7.0, resolution_mode="auto",
        source_identity=str(mol2),
    )
    record = state_provenance(state)
    assert record["candidate_source"] == "openbabel-canonical-smiles"
    assert record["target_ph"] == 7.0
    assert record["source_identity"] == str(mol2)
