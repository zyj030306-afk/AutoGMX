"""Behavioural transaction checks for standalone trust publication."""

import hashlib
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis import energy_landscape
from analysis import scientific_report
from analysis import standalone as sa
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from analysis.provenance import canonical_json, digest_json
from analysis.standalone import _summary_output_paths
from transaction_sampling import patch_unavailable_transaction_sampling, patch_unknown_planned_sampling


_run_standalone_analysis = sa.run_standalone_analysis


REPORT_FILES = (
    "MD_analysis_report.md", "MD_analysis_report.html", "MD_analysis_report.pdf",
    "MD_analysis_report_trace.json", "report_manifest.json",
)
TABLE_FILES = (
    "simulation_summary.csv", "simulation_summary.md", "figure_statistics.csv",
    "analysis_capabilities.csv",
)


def _bundle_bytes(root):
    paths = [
        root / "analysis_summary.json", root / "manifest" / "run_manifest.json",
        root / "manifest" / "artifact_manifest.json", root / "results" / "analysis_results.json",
        *root.glob("report/**/*"), *root.glob("tables/**/*"),
    ]
    return {path: path.read_bytes() for path in paths if path.is_file()}


def test_summary_output_paths_includes_current_trust_payloads(tmp_path):
    (tmp_path / "manifest").mkdir()
    (tmp_path / "results").mkdir()
    for relative in (
        "manifest/run_manifest.json", "manifest/artifact_manifest.json",
        "results/analysis_results.json",
    ):
        path = tmp_path / relative
        path.write_text("{}", encoding="utf-8")
    paths = _summary_output_paths({"output_root": str(tmp_path)})
    assert {path.relative_to(tmp_path).as_posix() for path in paths} == {
        "manifest/run_manifest.json", "manifest/artifact_manifest.json",
        "results/analysis_results.json",
    }


def test_summary_trust_snapshot_is_json_serialisable(tmp_path):
    summary = {
        "output_root": str(tmp_path),
        "trust_snapshot": {"run_id": "r", "execution_id": "e", "result_set_digest": "d"},
    }
    encoded = json.dumps(summary, ensure_ascii=False)
    assert json.loads(encoded)["trust_snapshot"]["result_set_digest"] == "d"


def _line(resid, resname, atom, number, x, y, z):
    return f"{resid:5d}{resname:<5s}{atom:>5s}{number:5d}{x:8.3f}{y:8.3f}{z:8.3f}"


def _synthetic_gro():
    rows = [
        _line(1, "ALA", "N", 1, 0.0, 0.0, 0.0),
        _line(1, "ALA", "CA", 2, 0.1, 0.0, 0.0),
        _line(1, "ALA", "C", 3, 0.2, 0.0, 0.0),
        _line(2, "GLY", "N", 4, 0.3, 0.0, 0.0),
        _line(2, "GLY", "CA", 5, 0.4, 0.0, 0.0),
        _line(2, "GLY", "C", 6, 0.5, 0.0, 0.0),
        _line(3, "LIG", "C1", 7, 1.0, 1.0, 1.0),
        _line(3, "LIG", "C2", 8, 1.1, 1.0, 1.0),
        _line(4, "SOL", "OW", 9, 2.0, 2.0, 2.0),
        _line(5, "NA", "NA", 10, 2.5, 2.5, 2.5),
    ]
    return "synthetic\n%d\n%s\n   3.0 3.0 3.0\n" % (len(rows), "\n".join(rows))


class _TrustRunner:
    """Small command runner that exercises the real standalone coordinator."""

    def __init__(self, *, fail_projection=False):
        self.calls = []
        self.fail_projection = fail_projection

    def raise_if_cancelled(self):
        return None

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(),
            env=None, timeout=None, allow_failure=False):
        self.calls.append([str(item) for item in command])
        assert all(Path(path).is_file() for path in required_inputs)
        Path(cwd).mkdir(parents=True, exist_ok=True)
        if self.fail_projection and "anaeig" in [str(item) for item in command]:
            return SimpleNamespace(
                command=tuple(map(str, command)), returncode=1,
                stdout="", stderr="forced projection failure", cwd=Path(cwd),
            )
        for output in expected_outputs:
            path = Path(output)
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.suffix.lower() == ".xvg":
                if "pc1_pc2" in path.name:
                    rows = [
                        f"{i} {(-1.5 if i % 2 else 1.6):.3f} {(-1.4 if i % 2 else 1.5):.3f}"
                        for i in range(200)
                    ]
                    path.write_text("@ title t\n" + "\n".join(rows) + "\n", encoding="utf-8")
                else:
                    path.write_text(
                        '@    xaxis  label "Time (ps)"\n0 0.10\n10 0.20\n20 0.25\n',
                        encoding="utf-8",
                    )
            else:
                path.write_bytes(b"generated")
        return SimpleNamespace(
            command=tuple(map(str, command)), returncode=0,
            stdout="", stderr="", cwd=Path(cwd),
        )


def _resolved_test_capabilities():
    return {
        "schema_version": 3,
        "version_command_ok": True,
        "gromacs_version": "2026.2",
        "help_commands": {
            "hbond": True, "hbond-legacy": True, "gyrate": True,
            "gyrate-legacy": True, "dssp": True, "do_dssp": True,
            "covar": True, "anaeig": True,
        },
        "features": {
            "gromacs_version": "2026.2",
            "hbond_backend": "modern-selection",
            "hbond_geometry": {
                "distance_cutoff_nm": 0.35, "angle_cutoff_degrees": 30.0,
                "donor_elements": ["N", "O"], "acceptor_elements": ["N", "O"],
                "resolved": True,
            },
            "gyrate_backend": "modern",
            "dssp_command": True, "do_dssp_command": False,
            "pca_fit_flag": ["-nofit"],
            "covar_boolean_options": {
                "fit": {"toggle_supported": True, "default": True},
                "pbc": {"toggle_supported": True, "default": True},
            },
            "anaeig_boolean_options": {
                "fit": {"toggle_supported": False},
                "pbc": {"toggle_supported": True, "default": True},
            },
            "pbc_disable_flags": {"rms": "-nopbc", "covar": "-nopbc"},
        },
    }


def _patch_coordinator(monkeypatch, *, report=True):
    patch_unavailable_transaction_sampling(monkeypatch, sa)
    patch_unknown_planned_sampling(monkeypatch, sa)

    def run_trust_fixture(*args, **kwargs):
        # This module exercises trust/report transactions with sentinel TPR/XTC
        # bytes. Sampling semantics are covered by the dedicated V14 tests, so
        # do not let the production positive-cap default try to parse a fake XTC.
        kwargs.setdefault("max_analysis_frames", 0)
        return _run_standalone_analysis(*args, **kwargs)

    monkeypatch.setattr(sa, "run_standalone_analysis", run_trust_fixture)
    monkeypatch.setattr(
        sa, "probe_analysis_features",
        lambda *_a, **_k: _resolved_test_capabilities(),
    )
    def fake_plot(_source, output_base, *_args, **_kwargs):
        output = Path(output_base).with_suffix(".png")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"png")
        return [output]

    monkeypatch.setattr(sa, "plot_xvg", fake_plot)
    monkeypatch.setattr(sa, "plot_pca_projection", fake_plot)
    monkeypatch.setattr(sa, "plot_distribution", fake_plot)
    monkeypatch.setattr(sa, "free_energy_landscape", fake_plot)
    monkeypatch.setattr(
        energy_landscape, "analyze_energy_landscape",
        lambda *_args, **_kwargs: {"basins": [{"id": 1}], "outputs": [], "warnings": []},
    )

    if report:
        def fake_report(output_root, *_args, result_snapshot=None, **_kwargs):
            assert result_snapshot is not None
            report_dir = Path(output_root) / "report"
            report_dir.mkdir(parents=True, exist_ok=True)
            identity = {
                "run_id": result_snapshot.run_id,
                "execution_id": result_snapshot.execution_id,
                "result_set_digest": result_snapshot.result_set_digest,
            }
            (report_dir / "MD_analysis_report.md").write_text(
                "# report\n" + result_snapshot.result_set_digest + "\n", encoding="utf-8",
            )
            (report_dir / "MD_analysis_report.html").write_text(
                "<html>" + result_snapshot.result_set_digest + "</html>", encoding="utf-8",
            )
            (report_dir / "MD_analysis_report.pdf").write_bytes(b"%PDF fake")
            (report_dir / "MD_analysis_report_trace.json").write_text(
                json.dumps({**identity, "schema_version": 1, "renderer_id": "test",
                            "rendered_results": [
                                {"result_key": item.key, "artifact_ids": list(item.artifacts)}
                                for item in result_snapshot.results
                            ]}),
                encoding="utf-8",
            )
            (report_dir / "report_manifest.json").write_text(
                json.dumps({**identity, "trace": "MD_analysis_report_trace.json"}),
                encoding="utf-8",
            )
            table_dir = Path(output_root) / "tables"
            table_dir.mkdir(exist_ok=True)
            for name in TABLE_FILES:
                (table_dir / name).write_text(result_snapshot.result_set_digest, encoding="utf-8")
            return {**identity, "markdown": str(report_dir / "MD_analysis_report.md"),
                    "html": str(report_dir / "MD_analysis_report.html"),
                    "pdf": str(report_dir / "MD_analysis_report.pdf"),
                    "trace": str(report_dir / "MD_analysis_report_trace.json"),
                    "manifest": str(report_dir / "report_manifest.json")}

        monkeypatch.setattr(sa, "generate_scientific_report", fake_report)


def _project(tmp_path):
    gro = tmp_path / "system.gro"
    if not gro.exists():
        gro.write_text(_synthetic_gro(), encoding="utf-8")
    tpr = tmp_path / "system.tpr"
    if not tpr.exists():
        tpr.write_bytes(b"tpr")
    xtc = tmp_path / "traj.xtc"
    if not xtc.exists():
        xtc.write_bytes(b"trajectory-v1")
    return sa.discover_inputs([tpr, xtc, gro]), tpr, xtc, gro


def _run(tmp_path, monkeypatch, *, runner=None, output=None, selection=None):
    _patch_coordinator(monkeypatch)
    inputs, _tpr, _xtc, _gro = _project(tmp_path)
    # These tests exercise trust/report publication with sentinel TPR/XTC
    # bytes, not sampling.  The positive-cap fail-closed contract is covered
    # by the dedicated V14 sampling tests.
    return sa.run_standalone_analysis(
        inputs, output or (tmp_path / "out"),
        selection or ["pca", "free_energy_landscape", "free_energy_basins"],
        runner=runner or _TrustRunner(),
        max_analysis_frames=0,
    )


def test_sampling_updates_survive_transient_file_access_denial(tmp_path, monkeypatch):
    sampling = tmp_path / "out" / "analysis_sampling.json"
    original_open = Path.open
    original_replace = os.replace
    observed = []

    def deny_direct_overwrite(path, mode="r", *args, **kwargs):
        if path == sampling and "w" in mode and path.exists():
            raise PermissionError(13, "sampling file is in use")
        return original_open(path, mode, *args, **kwargs)

    def replace_once_denied(source, target):
        if Path(target) == sampling and sampling.exists() and not observed:
            observed.append(json.loads(sampling.read_text(encoding="utf-8")))
            raise PermissionError(13, "sampling file is briefly in use")
        return original_replace(source, target)

    monkeypatch.setattr(Path, "open", deny_direct_overwrite)
    monkeypatch.setattr(os, "replace", replace_once_denied)
    _run(tmp_path, monkeypatch)

    assert len(observed) == 1
    assert "trajectory_capability_realized" not in observed[0]
    final = json.loads(sampling.read_text(encoding="utf-8"))
    assert "trajectory_capability_realized" in final
    assert not list(sampling.parent.glob(".analysis_sampling.json.*.tmp"))


def test_success_publishes_three_trust_files_and_one_canonical_digest(tmp_path, monkeypatch):
    summary = _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    paths = [
        root / "manifest" / "run_manifest.json",
        root / "manifest" / "artifact_manifest.json",
        root / "results" / "analysis_results.json",
    ]
    assert all(path.is_file() for path in paths)
    manifest = json.loads(paths[1].read_text(encoding="utf-8"))
    mirror = json.loads(paths[2].read_text(encoding="utf-8"))
    trace = json.loads((root / "report" / "MD_analysis_report_trace.json").read_text())
    report_manifest = json.loads((root / "report" / "report_manifest.json").read_text())
    stored_summary = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    expected_identity = {key: mirror[key] for key in ("run_id", "execution_id", "result_set_digest")}
    assert summary["trust_snapshot"] == stored_summary["trust_snapshot"] == expected_identity
    assert json.loads(paths[0].read_text())["object_registry_digest"] == digest_json({
        "receptor_group": "Receptor", "ligand_resnames": summary["inputs"]["ligand_resnames"],
        "primary_ligand_resname": summary["inputs"]["primary_ligand_resname"],
        "multimer_mode": False, "aggregate_group": None,
    })
    assert {
        summary["result_set_digest"], manifest["result_set_digest"],
        mirror["result_set_digest"], trace["result_set_digest"],
        report_manifest["result_set_digest"],
    } == {summary["result_set_digest"]}
    assert all(item["analysis_id"] != "publication_control" for item in mirror["results"])
    controls = [item for item in manifest["artifacts"] if item["analysis_id"] == "publication_control"]
    assert {item["relative_path"] for item in controls} == {
        "analysis_summary.json", *(f"report/{name}" for name in REPORT_FILES),
    }
    assert all(item["status"] == "NOT_APPLICABLE" for item in controls)
    assert manifest["revision"] == 1 and manifest["previous_manifest_sha256"] is None
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"


def test_run_identity_uses_content_not_absolute_paths(tmp_path):
    from analysis.provenance import build_run_provenance

    first = tmp_path / "one"
    second = tmp_path / "two"
    for root in (first, second):
        root.mkdir()
        for name, data in (("in.tpr", b"tpr"), ("source.xtc", b"source"), ("analysis.xtc", b"analysis")):
            (root / name).write_bytes(data)
    kwargs = dict(
        workflow_version="0.6.14", analysis_version="0.6.14",
        system_atom_count=10, object_registry={"receptor_group": "Protein"},
        start_ps=0.0, end_ps=None,
    )
    one = build_run_provenance(root=first, project_id="one", tpr=first / "in.tpr",
                               source_trajectory=first / "source.xtc", analysis_trajectory=first / "analysis.xtc", **kwargs)
    two = build_run_provenance(root=second, project_id="two", tpr=second / "in.tpr",
                               source_trajectory=second / "source.xtc", analysis_trajectory=second / "analysis.xtc", **kwargs)
    assert one.run_id == two.run_id
    assert str(first) not in one.run_id and str(second) not in two.run_id
    (second / "analysis.xtc").write_bytes(b"analysis-changed")
    changed = build_run_provenance(root=second, project_id="two", tpr=second / "in.tpr",
                                   source_trajectory=second / "source.xtc", analysis_trajectory=second / "analysis.xtc", **kwargs)
    assert changed.run_id != one.run_id


def test_failed_second_pca_blocks_derived_results_and_excludes_stale_paths(tmp_path, monkeypatch):
    _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    previous_bytes = (root / "manifest" / "artifact_manifest.json").read_bytes()
    previous = json.loads(previous_bytes)
    old_history = {path: path.read_bytes() for path in (root / "manifest" / "history").rglob("*.json")}
    stale_pc = root / "analysis" / "pca" / "pc1_pc2.xvg"
    stale_basin = root / "analysis" / "free_energy_landscape" / "pc1_pc2_basins" / "old.png"
    stale_basin.parent.mkdir(parents=True, exist_ok=True)
    stale_basin.write_bytes(b"old")
    stale_fel = root / "analysis" / "free_energy_landscape" / "pc1_pc2_fes.png"
    stale_fel.write_bytes(b"old-fel")
    (tmp_path / "traj.xtc").write_bytes(b"trajectory-v2")
    _patch_coordinator(monkeypatch)
    inputs, _tpr, _xtc, _gro = _project(tmp_path)
    derived_calls = []
    def forbidden_derived(*_args, **_kwargs):
        derived_calls.append(True)
        raise AssertionError("failed current PCA must not invoke FEL or basin generation")
    monkeypatch.setattr(sa, "free_energy_landscape", forbidden_derived)
    monkeypatch.setattr(energy_landscape, "analyze_energy_landscape", forbidden_derived)
    summary = sa.run_standalone_analysis(
        inputs, root, ["pca", "free_energy_landscape", "free_energy_basins"], runner=_TrustRunner(fail_projection=True),
    )
    assert not derived_calls
    assert stale_pc.is_file() and stale_basin.is_file() and stale_fel.is_file()
    outcomes = {(item["analysis"], item["target"]): item["status"] for item in summary["analysis_outcomes"]}
    assert outcomes[("pca", "pc1-pc2-projection")] == "failed"
    assert outcomes[("free_energy_landscape", "pc1-pc2-projection")] == "upstream-missing"
    assert outcomes[("free_energy_basins", "pc1-pc2-projection")] == "upstream-missing"
    assert all("old.png" not in json.dumps(item) for item in summary["figure_records"])
    for report_file in ("MD_analysis_report_trace.json", "report_manifest.json"):
        assert "old.png" not in (root / "report" / report_file).read_text(encoding="utf-8")
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS"
    assert loaded.snapshot.get("pca_projection::pc1-pc2-projection").status.value == "FAILED"
    assert loaded.snapshot.get("free_energy_landscape::pc1-pc2-projection").status.value == "BLOCKED"
    assert loaded.snapshot.get("free_energy_basins::pc1-pc2-projection").status.value == "BLOCKED"
    manifest = json.loads((root / "manifest" / "artifact_manifest.json").read_text())
    assert manifest["revision"] == previous["revision"] + 1
    assert manifest["execution_id"] != previous["execution_id"]
    assert manifest["previous_manifest_sha256"] == hashlib.sha256(previous_bytes).hexdigest()
    assert all(path.read_bytes() == data for path, data in old_history.items())
    current_history = root / "manifest" / "history" / manifest["execution_id"] / f"revision-{manifest['revision']:04d}.json"
    assert current_history.read_bytes() == (root / "manifest" / "artifact_manifest.json").read_bytes()
    stale_paths = {path.relative_to(root).as_posix() for path in (stale_pc, stale_fel, stale_basin)}
    assert stale_paths.isdisjoint(item["relative_path"] for item in manifest["artifacts"])
    stale_ids = {item["artifact_id"] for item in previous["artifacts"] if item["relative_path"] in stale_paths}
    trace = json.loads((root / "report" / "MD_analysis_report_trace.json").read_text())
    assert stale_ids.isdisjoint(aid for item in trace["rendered_results"] for aid in item["artifact_ids"])


def test_failed_pca_also_blocks_standalone_fel_only_gate(tmp_path, monkeypatch):
    selection = ["pca", "free_energy_landscape"]
    _run(tmp_path, monkeypatch, selection=selection)
    root = tmp_path / "out"
    stale_fel = root / "analysis" / "free_energy_landscape" / "pc1_pc2_fes.png"
    assert stale_fel.is_file()
    derived_calls = []

    def forbidden(*_args, **_kwargs):
        derived_calls.append(True)
        raise AssertionError("stale PCA cannot trigger FEL-only generation")

    monkeypatch.setattr(sa, "free_energy_landscape", forbidden)
    (tmp_path / "traj.xtc").write_bytes(b"trajectory-v2")
    inputs, *_ = _project(tmp_path)
    sa.run_standalone_analysis(inputs, root, selection, runner=_TrustRunner(fail_projection=True))
    assert not derived_calls and stale_fel.is_file()
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS"
    assert loaded.snapshot.get("free_energy_landscape::pc1-pc2-projection").status.value == "BLOCKED"
    manifest = json.loads((root / "manifest" / "artifact_manifest.json").read_text())
    assert stale_fel.relative_to(root).as_posix() not in {item["relative_path"] for item in manifest["artifacts"]}


def test_publish_crash_restores_current_bundle_byte_for_byte(tmp_path, monkeypatch):
    _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    tracked = [
        root / "analysis_summary.json", root / "manifest" / "run_manifest.json",
        root / "manifest" / "artifact_manifest.json", root / "results" / "analysis_results.json",
        *(root / "report" / name for name in (
            "MD_analysis_report.md", "MD_analysis_report.html", "MD_analysis_report.pdf",
            "MD_analysis_report_trace.json", "report_manifest.json",
        )),
    ]
    before = {path: path.read_bytes() for path in tracked}
    (tmp_path / "traj.xtc").write_bytes(b"trajectory-v2")
    _patch_coordinator(monkeypatch)
    monkeypatch.setattr(sa, "publish_manifest_revision", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("crash")))
    inputs, _tpr, _xtc, _gro = _project(tmp_path)
    with pytest.raises(RuntimeError, match="crash"):
        sa.run_standalone_analysis(inputs, root, ["pca", "free_energy_landscape", "free_energy_basins"], runner=_TrustRunner())
    assert {path: path.read_bytes() for path in tracked} == before


@pytest.mark.parametrize("missing", REPORT_FILES)
def test_missing_required_report_rejects_and_restores_bundle(tmp_path, monkeypatch, missing):
    _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    before = _bundle_bytes(root)
    original = sa.generate_scientific_report

    def incomplete(*args, **kwargs):
        report = original(*args, **kwargs)
        (root / "report" / missing).unlink()
        return report

    monkeypatch.setattr(sa, "generate_scientific_report", incomplete)
    (tmp_path / "traj.xtc").write_bytes(b"trajectory-v2")
    inputs, *_ = _project(tmp_path)
    with pytest.raises(ValueError, match="report bundle is incomplete"):
        sa.run_standalone_analysis(inputs, root, ["pca", "free_energy_landscape", "free_energy_basins"], runner=_TrustRunner())
    assert _bundle_bytes(root) == before


@pytest.mark.parametrize("source", ["return", "MD_analysis_report_trace.json", "report_manifest.json"])
@pytest.mark.parametrize("field", ["run_id", "execution_id", "result_set_digest"])
@pytest.mark.parametrize("change", ["missing", "mismatched"])
def test_incomplete_report_identity_rejects_and_restores_bundle(tmp_path, monkeypatch, source, field, change):
    _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    before = _bundle_bytes(root)
    original = sa.generate_scientific_report

    def invalid(*args, **kwargs):
        report = original(*args, **kwargs)
        path = root / "report" / source
        payload = report if source == "return" else json.loads(path.read_text())
        if change == "missing":
            payload.pop(field)
        else:
            payload[field] = "other"
        if source != "return":
            path.write_text(json.dumps(payload), encoding="utf-8")
        return report

    monkeypatch.setattr(sa, "generate_scientific_report", invalid)
    (tmp_path / "traj.xtc").write_bytes(b"trajectory-v2")
    inputs, *_ = _project(tmp_path)
    with pytest.raises(ValueError, match="identity is incomplete or mismatched"):
        sa.run_standalone_analysis(inputs, root, ["pca", "free_energy_landscape", "free_energy_basins"], runner=_TrustRunner())
    assert _bundle_bytes(root) == before


@pytest.mark.parametrize("phase", ["render", "publish", "mirror"])
def test_failed_execution_restores_old_tables_and_removes_new_files(tmp_path, monkeypatch, phase):
    _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    before = _bundle_bytes(root)
    original = sa.generate_scientific_report

    def fail(*_args, **_kwargs):
        raise OSError("injected bundle failure")

    def render(*args, **kwargs):
        report = original(*args, **kwargs)
        for folder in ("tables", "report"):
            (root / folder / "nested").mkdir()
            (root / folder / "nested" / "new.csv").write_text("uncommitted", encoding="utf-8")
        if phase == "render":
            fail()
        return report

    monkeypatch.setattr(sa, "generate_scientific_report", render)
    if phase == "publish":
        monkeypatch.setattr(sa, "publish_manifest_revision", fail)
    elif phase == "mirror":
        monkeypatch.setattr(sa, "write_frozen_registry", fail)
    (tmp_path / "traj.xtc").write_bytes(b"trajectory-v2")
    inputs, *_ = _project(tmp_path)
    with pytest.raises(OSError, match="injected bundle failure"):
        sa.run_standalone_analysis(inputs, root, ["pca", "free_energy_landscape", "free_energy_basins"], runner=_TrustRunner())
    assert _bundle_bytes(root) == before


def test_no_report_cannot_create_first_trusted_publication(tmp_path, monkeypatch):
    _patch_coordinator(monkeypatch)
    monkeypatch.setattr(sa, "generate_scientific_report", lambda *_args, **_kwargs: {})
    inputs, *_ = _project(tmp_path)
    root = tmp_path / "out"
    with pytest.raises(ValueError, match="identity"):
        sa.run_standalone_analysis(inputs, root, ["pca"], runner=_TrustRunner())
    assert not _bundle_bytes(root)
    assert load_snapshot_or_legacy(root).status.value != "SUCCESS"


@pytest.mark.parametrize("relative,field", [
    (f"report/{name}", field)
    for name in ("MD_analysis_report_trace.json", "report_manifest.json")
    for field in ("run_id", "execution_id", "result_set_digest")
] + [("analysis_summary.json", "trust_snapshot"), ("analysis_summary.json", "result_set_digest")])
def test_verifier_rejects_rehashed_controls_with_missing_identity(tmp_path, monkeypatch, relative, field):
    _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    path = root / relative
    payload = json.loads(path.read_text(encoding="utf-8"))
    if field == "trust_snapshot":
        payload[field].pop("execution_id")
    else:
        payload.pop(field)
    path.write_text(canonical_json(payload), encoding="utf-8")
    manifest_path = root / "manifest" / "artifact_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    record = next(item for item in manifest["artifacts"] if item["relative_path"] == relative)
    record["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    record["size"] = path.stat().st_size
    record["artifact_id"] = digest_json({key: record[key] for key in (
        "run_id", "execution_id", "analysis_id", "object_id", "relative_path", "sha256",
    )})
    # Keep every file hash and manifest-history link valid: rejection must be
    # due to the missing semantic identity, not incidental byte tampering.
    manifest_path.write_text(canonical_json(manifest), encoding="utf-8")
    history = root / "manifest" / "history" / manifest["execution_id"] / f"revision-{manifest['revision']:04d}.json"
    history.write_bytes(manifest_path.read_bytes())
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "INVALID" and loaded.snapshot is None


@pytest.mark.parametrize("relative", ["analysis_summary.json", *(f"report/{name}" for name in REPORT_FILES)])
def test_verifier_requires_every_generated_control_record(tmp_path, monkeypatch, relative):
    _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    manifest_path = root / "manifest" / "artifact_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["artifacts"] = [item for item in manifest["artifacts"] if item["relative_path"] != relative]
    manifest_path.write_text(canonical_json(manifest), encoding="utf-8")
    history = root / "manifest" / "history" / manifest["execution_id"] / f"revision-{manifest['revision']:04d}.json"
    history.write_bytes(manifest_path.read_bytes())
    assert load_snapshot_or_legacy(root).status.value == "INVALID"


def test_real_report_bundle_and_table_rollback(tmp_path, monkeypatch):
    _patch_coordinator(monkeypatch, report=False)
    inputs, *_ = _project(tmp_path)
    root = tmp_path / "out"
    sa.run_standalone_analysis(inputs, root, ["pca"], runner=_TrustRunner())
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"
    assert all((root / "report" / name).is_file() for name in REPORT_FILES)
    assert all((root / "tables" / name).is_file() for name in TABLE_FILES)
    before = _bundle_bytes(root)

    def fail(*_args, **_kwargs):
        raise OSError("injected real PDF failure")

    monkeypatch.setattr(scientific_report, "_write_pdf", fail)
    (tmp_path / "traj.xtc").write_bytes(b"trajectory-v2")
    with pytest.raises(OSError, match="injected real PDF failure"):
        sa.run_standalone_analysis(inputs, root, ["pca"], runner=_TrustRunner())
    assert _bundle_bytes(root) == before


def test_trusted_cache_reuse_and_legacy_cache_are_distinct(tmp_path, monkeypatch):
    summary = _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    inputs, _tpr, _xtc, _gro = _project(tmp_path)
    reused = sa.run_standalone_analysis(inputs, root, ["pca", "free_energy_landscape", "free_energy_basins"], runner=_TrustRunner())
    assert reused["cache_hit"] is True
    assert reused["trust_snapshot"]["execution_id"] == summary["trust_snapshot"]["execution_id"]
    reused_threads = sa.run_standalone_analysis(
        inputs, root, ["pca", "free_energy_landscape", "free_energy_basins"],
        runner=_TrustRunner(), analysis_cpu_threads=8,
    )
    assert reused_threads["cache_hit"] is True
    assert reused_threads["execution_cache_reused"] is True
    assert reused_threads["requested_analysis_cpu_threads"] == 8
    assert reused_threads["trust_snapshot"]["execution_id"] == summary["trust_snapshot"]["execution_id"]

    legacy_root = tmp_path / "legacy"
    legacy_root.mkdir()
    signature, _payload = sa._analysis_cache_signature(
        inputs, ["pca", "free_energy_landscape", "free_energy_basins"], start_ns=0.0, end_ns=None, gmx="gmx",
            max_analysis_frames=5000, analysis_cpu_threads=0, generate_complex_only=False,
            animation_max_frames=180, animation_fps=20, language="zh", multimer_mode=False,
            aggregate_fingerprint=None,
            scientific_backend_fingerprint=sa.scientific_backend_fingerprint(
                _resolved_test_capabilities()
            ),
            metric_definitions=sa.planned_metric_definitions(
                ["pca", "free_energy_landscape", "free_energy_basins"],
                index=root / "index.ndx", ligand_groups=["Ligand_LIG"],
                capabilities=_resolved_test_capabilities(), contact_cutoff_nm=0.45,
                contact_atom_basis="heavy-atom", receptor_group="Protein",
            ),
        )
    (legacy_root / "analysis_summary.json").write_text(
        json.dumps({"cache_signature": signature}), encoding="utf-8",
    )
    # Inputs are deliberately placed beside the old cache, as in a real
    # project cache; no trusted files are synthesized during this return path.
    result = sa.run_standalone_analysis(
        inputs, legacy_root,
        ["pca", "free_energy_landscape", "free_energy_basins"],
        runner=_TrustRunner(), max_analysis_frames=5000,
    )
    assert result["trust_status"] == "LEGACY_UNVERIFIED"
    assert not (legacy_root / "manifest" / "artifact_manifest.json").exists()


def test_copied_schema2_cache_fails_closed_on_root_relocation(
    tmp_path, monkeypatch,
):
    original_summary = _run(tmp_path, monkeypatch)
    original_root = tmp_path / "out"
    inputs, tpr, xtc, gro = _project(tmp_path)
    moved_project = tmp_path / "moved-project"
    moved_project.mkdir()
    moved_tpr = moved_project / tpr.name
    moved_xtc = moved_project / xtc.name
    moved_gro = moved_project / gro.name
    for source, destination in (
        (tpr, moved_tpr), (xtc, moved_xtc), (gro, moved_gro),
    ):
        shutil.copy2(source, destination)
    moved_root = moved_project / "analysis"
    shutil.copytree(original_root, moved_root)
    moved_inputs = sa.discover_inputs([moved_tpr, moved_xtc, moved_gro])
    preserved = {
        path: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in [*moved_root.glob("manifest/history/**/*.json"),
                     *moved_root.glob("analysis/**/*.xvg"),
                     moved_root / "results/analysis_results.json"]
    }

    # Schema-2 publication markers bind the original absolute root. A copied
    # cache must therefore stay INVALID and cannot be adopted as a cache hit;
    # historical schema-1 relocation remains covered by the legacy fixtures.
    moved_loaded = load_snapshot_or_legacy(moved_root)
    assert moved_loaded.status.value == "INVALID"
    assert moved_loaded.snapshot is None
    with pytest.raises(ValueError, match="root mismatch|marker"):
        sa.run_standalone_analysis(
            moved_inputs,
            moved_root,
            ["pca", "free_energy_landscape", "free_energy_basins"],
            runner=_TrustRunner(),
        )
    assert all(hashlib.sha256(path.read_bytes()).hexdigest() == digest
               for path, digest in preserved.items())
    copied = json.loads((moved_root / "results/analysis_results.json").read_text(encoding="utf-8"))
    assert copied["result_set_digest"] == original_summary["trust_snapshot"]["result_set_digest"]


def test_v9_geometry_role_hash_change_forces_standalone_reanalysis(tmp_path, monkeypatch):
    _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    original = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    geometry = Path(original["trajectory_roles"]["geometry"]["path"])
    geometry.write_bytes(geometry.read_bytes() + b"tampered")
    inputs, *_ = _project(tmp_path)
    rerun = sa.run_standalone_analysis(
        inputs, root, ["pca", "free_energy_landscape", "free_energy_basins"],
        runner=_TrustRunner(),
    )
    assert rerun["cache_hit"] is False
    assert rerun["trajectory_roles"]["geometry"]["sha256"] == hashlib.sha256(
        geometry.read_bytes()
    ).hexdigest()


@pytest.mark.parametrize("tamper", ["missing", "changed"])
def test_missing_or_tampered_current_mirror_is_invalid(tmp_path, monkeypatch, tamper):
    _run(tmp_path, monkeypatch)
    mirror = tmp_path / "out" / "results" / "analysis_results.json"
    if tamper == "missing":
        # A historical top-level compatibility mirror must not make the
        # required current results/ mirror optional.
        (tmp_path / "out" / "analysis_results.json").write_bytes(mirror.read_bytes())
        mirror.unlink()
    else:
        mirror.write_bytes(mirror.read_bytes() + b"tampered")
    loaded = load_snapshot_or_legacy(tmp_path / "out")
    assert loaded.status.value == "INVALID" and loaded.snapshot is None
