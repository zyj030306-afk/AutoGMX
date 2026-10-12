"""Regressions extracted from the user's v0.5.17 analysis report."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from analysis.standalone import ALL_ANALYSES, detect_ligand_resnames
from analysis.standard import run_standard_analyses


def _assert_unknown_hbond_fallback(root, tpr, xtc, data):
    """An unreadable TPR cannot establish absent donor/acceptor chemistry."""
    from analysis.artifact_manifest import ArtifactManifestWriter
    from analysis.legacy_result_adapter import adapt_current_analysis
    from analysis.provenance import build_run_provenance
    from analysis.result_model import AnalysisStatus

    outcome = next(item for item in data['analysis_outcomes'] if item['analysis'] == 'hbond')
    parameters = outcome['provenance']['parameters']
    assert outcome['status'] == 'produced'
    assert parameters['element_preflight'] == 'unknown-elements'
    assert parameters['initial_backend'] == 'modern-selection'
    assert parameters['fallback_backend'] == 'hbond-legacy'
    assert parameters['semantic_fallback'] is True
    assert parameters['initial_failure_reason']
    assert [attempt['subcommand'] for attempt in parameters['command_attempts']] == ['hbond', 'hbond-legacy']
    provenance = build_run_provenance(root=root, project_id='unknown-hbond-regression',
        workflow_version='0.6.34', analysis_version='0.6.34', tpr=tpr,
        source_trajectory=xtc, analysis_trajectory=xtc, system_atom_count=4,
        object_registry={}, execution_id='unknown-hbond-regression')
    snapshot = adapt_current_analysis(root, standard=data,
        provenance=provenance, artifacts=ArtifactManifestWriter(root, provenance)).freeze()
    count = next(result for result in snapshot.results if result.analysis_id == 'hbond_count')
    assert count.status is AnalysisStatus.SUSPECT
    assert count.details['scientific_validation']['code'] == 'HBOND_BACKEND_SEMANTICS_WARNING'
    assert not count.allows_scientific_interpretation
    frozen_diagnostic = count.details['scientific_validation']['details']
    assert frozen_diagnostic['initial_backend'] == 'modern-selection'
    assert frozen_diagnostic['fallback_backend'] == 'legacy-subcommand'
    assert frozen_diagnostic['initial_failure_reason'] == parameters['initial_failure_reason']


def _gro_line(
    resid: int,
    resname: str,
    atom: str,
    atomid: int,
) -> str:
    return (
        f"{resid:5d}{resname:<5s}{atom:>5s}{atomid:5d}"
        f"{0:8.3f}{0:8.3f}{0:8.3f}"
    )


def _analysis_inputs(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    tpr = tmp_path / "md.tpr"
    xtc = tmp_path / "md_fit.xtc"
    edr = tmp_path / "missing.edr"
    index = tmp_path / "index.ndx"
    for path in (tpr, xtc, index):
        path.write_bytes(b"x")
    (tmp_path / "md_center.xtc").write_bytes(b"geometry")
    return tpr, xtc, edr, index


def _groups(*, calpha: bool = True, ligands: bool = True) -> dict[str, int | None]:
    result: dict[str, int | None] = {
        "System": 0,
        "Protein": 4,
        "Nucleic": None,
        "Backbone": 5,
        "C-alpha": 6 if calpha else None,
        "Complex": 9,
        "Ligand": 8 if ligands else None,
    }
    if ligands:
        result.update({
            "Ligand_L01": 10,
            "Ligand_L02": 11,
            "Ligand_L03": 12,
        })
    return result


def _options(*, tmp_path: Path | None = None, **enabled: bool) -> dict[str, object]:
    result: dict[str, object] = {name: False for name in ALL_ANALYSES}
    result.update(enabled)
    result["trajectory_preprocessed_time_range"] = True
    result["start_time_ns"] = 10.0
    result["end_time_ns"] = 50.0
    if tmp_path is not None:
        result["geometry_analysis_trajectory"] = str(tmp_path / "md_center.xtc")
    return result


class _OutputRunner:
    def __init__(
        self,
        *,
        hbond_error: str | None = None,
        fail_subcommands: set[str] | None = None,
    ) -> None:
        self.calls: list[list[str]] = []
        self.stdins: list[str | None] = []
        self.hbond_error = hbond_error
        self.fail_subcommands = set(fail_subcommands or set())

    def run(
        self,
        command,
        *,
        cwd,
        stdin=None,
        required_inputs=(),
        expected_outputs=(),
        env=None,
        timeout=None,
        allow_failure=False,
    ):
        argv = [str(item) for item in command]
        self.calls.append(argv)
        self.stdins.append(stdin)
        subcommand = argv[1] if len(argv) > 1 else ""
        if subcommand == "hbond" and self.hbond_error is not None:
            return SimpleNamespace(
                returncode=1, stdout="", stderr=self.hbond_error,
            )
        if subcommand in self.fail_subcommands:
            return SimpleNamespace(
                returncode=1,
                stdout="",
                stderr="Fatal error:\nsynthetic command failure\n",
            )
        Path(cwd).mkdir(parents=True, exist_ok=True)
        for raw in expected_outputs:
            output = Path(raw)
            output.parent.mkdir(parents=True, exist_ok=True)
            if output.suffix.lower() == ".xvg":
                output.write_text(
                    '@ xaxis label "Time (ps)"\n'
                    '@ yaxis label "Value"\n'
                    "0 0.1\n10 0.2\n",
                    encoding="utf-8",
                )
            else:
                output.write_bytes(b"x")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def test_real_solution_components_are_not_ligand_groups(tmp_path: Path) -> None:
    # Names mirror the real report, with common force-field aliases added.
    names = [
        "ALA", "L01", "L02", "L03", "NH4", "NA", "CLA", "TRIS",
        "HEPES", "GOL", "DMSO", "SOL",
    ]
    gro = tmp_path / "real_solution.gro"
    gro.write_text(
        f"real-report-regression\n{len(names)}\n"
        + "\n".join(
            _gro_line(index, name, "C", index)
            for index, name in enumerate(names, start=1)
        )
        + "\n   3.0 3.0 3.0\n",
        encoding="utf-8",
    )

    assert detect_ligand_resnames(gro) == ["L01", "L02", "L03"]
    # An explicit user override remains authoritative.
    assert detect_ligand_resnames(
        gro, include_resnames=["NH4"],
    ) == ["L01", "L02", "L03", "NH4"]


def test_no_donor_hbond_with_unknown_elements_keeps_concise_suspect_fallback(
    tmp_path: Path,
) -> None:
    tpr, xtc, edr, index = _analysis_inputs(tmp_path)
    index.write_text('[ Protein ]\n1 2\n[ Ligand_L01 ]\n3 4\n', encoding='ascii')
    real_diagnostic = """
Program:     gmx hbond, version 2025.1
Inconsistency in user input:
Selection Ligand_L01' has no donors AND has no acceptors! Nothing to be done.
For more information and tips for troubleshooting, please check the GROMACS
website at https://manual.gromacs.org/current/user-guide/run-time-errors.html
"""
    runner = _OutputRunner(hbond_error=real_diagnostic)
    groups = _groups()
    groups.pop("Ligand_L02")
    groups.pop("Ligand_L03")
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        groups, _options(tmp_path=tmp_path, hbond=True), runner,
    )

    hbond_calls = [
        call[1] for call in runner.calls
        if len(call) > 1 and call[1].startswith("hbond")
    ]
    assert hbond_calls == ["hbond", "hbond-legacy"]
    outcomes = [
        item for item in result["analysis_outcomes"]
        if item["analysis"] == "hbond"
    ]
    assert len(outcomes) == 1
    _assert_unknown_hbond_fallback(tmp_path, tpr, xtc, result)
    assert len(result["warnings"]) == 2  # concise H-bond notice + missing EDR
    assert all("Program:" not in item for item in result["warnings"])
    assert all("legacy=" not in item for item in result["warnings"])


def test_no_donor_acceptor_wording_variant_with_unknown_elements_keeps_suspect_fallback(
    tmp_path: Path,
) -> None:
    tpr, xtc, edr, index = _analysis_inputs(tmp_path)
    index.write_text('[ Protein ]\n1 2\n[ Ligand_L01 ]\n3 4\n', encoding='ascii')
    diagnostic = (
        "Inconsistency in user input: Selection Ligand_L01 has no hydrogen-bond "
        "donors; reference selection Protein has no hydrogen bond acceptors."
    )
    runner = _OutputRunner(hbond_error=diagnostic)
    groups = _groups()
    groups.pop("Ligand_L02")
    groups.pop("Ligand_L03")
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis-variant",
        groups, _options(tmp_path=tmp_path, hbond=True), runner,
    )

    assert [
        call[1] for call in runner.calls
        if len(call) > 1 and call[1].startswith("hbond")
    ] == ["hbond", "hbond-legacy"]
    _assert_unknown_hbond_fallback(tmp_path, tpr, xtc, result)


def test_anaeig_receives_version_tolerant_group_input_and_provenance(
    tmp_path: Path,
) -> None:
    tpr, xtc, edr, index = _analysis_inputs(tmp_path)
    reference = tmp_path / "analysis_reference.gro"
    reference.write_bytes(b"x")
    runner = _OutputRunner()
    options = _options(pca=True)
    options["analysis_reference_structure"] = str(reference)
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        _groups(), options, runner,
    )

    anaeig_index = next(
        index for index, call in enumerate(runner.calls)
        if len(call) > 1 and call[1] == "anaeig"
    )
    assert runner.stdins[anaeig_index] == "5\n5\n"
    anaeig_call = runner.calls[anaeig_index]
    assert anaeig_call[anaeig_call.index("-s") + 1] == str(reference)
    projection = tmp_path / "analysis" / "pca" / "pc1_pc2.xvg"
    assert str(projection) in result["produced"]
    trace = result["provenance"][str(projection)]
    assert trace["object_a"]["group"] == "Backbone"
    assert trace["object_b"]["group"] == "PC1/PC2"
    assert trace["selection"]["fit"] == "Backbone"
    assert trace["time_window_ns"] == {"start": 10.0, "end": 50.0}
    assert trace["metric"].startswith("trajectory projection")
    assert trace["unit"] == "nm"


def test_outcome_statuses_distinguish_failure_missing_and_not_applicable(
    tmp_path: Path,
) -> None:
    tpr, xtc, edr, index = _analysis_inputs(tmp_path)
    runner = _OutputRunner(fail_subcommands={"rms"})
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        _groups(calpha=False, ligands=False),
        _options(tmp_path=tmp_path, rmsd=True, hbond=True, dccm=True),
        runner,
    )
    statuses = {
        (item["analysis"], item["status"])
        for item in result["analysis_outcomes"]
    }
    assert ("rmsd", "failed") in statuses
    assert ("hbond", "not-applicable") in statuses
    assert ("dccm", "not-applicable") in statuses
    assert ("thermodynamics", "upstream-missing") in statuses
