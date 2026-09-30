"""Standalone analysis backend: discovery, selection, export, and a full run (0.5.5)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis import standalone as sa


# --- pure logic -------------------------------------------------------------

def test_discover_inputs_prefers_xtc_and_reports_missing(tmp_path):
    for name in ("system.tpr", "traj.xtc", "md.trr", "ener.edr", "sys.ndx"):
        (tmp_path / name).write_bytes(b"x")
    inputs = sa.discover_inputs([tmp_path])
    assert inputs.topology.name == "system.tpr"
    assert inputs.trajectory.name == "traj.xtc"  # xtc preferred over trr
    assert inputs.energy.name == "ener.edr" and inputs.index.name == "sys.ndx"
    assert inputs.runnable()[0] is True
    assert any("多个轨迹" in w for w in inputs.warnings)


def test_discover_inputs_missing_topology_is_not_runnable(tmp_path):
    (tmp_path / "only.xtc").write_bytes(b"x")
    inputs = sa.discover_inputs([tmp_path])
    ready, problems = inputs.runnable()
    assert ready is False and any("拓扑" in p for p in problems)


def test_normalize_selection_expands_presets_and_filters():
    got = sa.normalize_selection(["protein_ligand", "pca", "bogus"])
    assert got == ["rmsd", "rmsf", "hbond", "distance", "contacts", "pca"]
    assert sa.normalize_selection(["all"]) == sa.ALL_ANALYSES


def test_selection_to_options_sets_flags_and_time():
    options = sa.selection_to_options(["rmsd", "pca"], start_ns=5, end_ns=50)
    assert options["rmsd"] is True and options["pca"] is True and options["hbond"] is False
    assert options["start_time_ns"] == 5.0 and options["end_time_ns"] == 50.0


def test_analysis_command_estimate_and_tracking_runner(tmp_path):
    gro = tmp_path / "system.gro"
    gro.write_text(_synthetic_gro(), encoding="utf-8")
    inputs = sa.AnalysisInputs(
        topology=tmp_path / "system.tpr",
        trajectory=tmp_path / "md.xtc",
        coordinates=gro,
        energy=tmp_path / "md.edr",
        ligand_resnames=["LIG"],
    )
    estimate = sa.estimate_analysis_command_count(
        inputs, ["rmsd", "contacts", "pca"],
    )
    assert estimate >= 4 + 3 + 2 + 2 + 8

    events = []
    delegate = _FakeRunner()
    tracked = sa.AnalysisProgressRunner(
        delegate, estimate, lambda message, done, total: events.append(
            (message, done, total)
        ),
    )
    tracked.run(["gmx", "rms"], cwd=tmp_path)
    assert events[0][1] == 0
    assert events[-1][1] == 1
    assert events[-1][2] == estimate


def test_export_xvg_to_csv(tmp_path):
    xvg = tmp_path / "r.xvg"
    xvg.write_text('@    xaxis  label "Time (ps)"\n@ s0 legend "RMSD"\n0 0.1\n10 0.2\n', encoding="utf-8")
    csv_path = sa.export_xvg_to_csv(xvg, tmp_path / "r.csv")
    text = csv_path.read_text(encoding="utf-8")
    assert "Time (ps),RMSD" in text and "10,0.2" in text.replace(".0,", ",")


def test_detect_ligand_resnames(tmp_path):
    gro = _synthetic_gro()
    path = tmp_path / "c.gro"
    path.write_text(gro, encoding="utf-8")
    assert sa.detect_ligand_resnames(path) == ["LIG"]  # protein/water/ion excluded


def test_analysis_sampling_caps_frames_uniformly(monkeypatch, tmp_path):
    class _Trajectory:
        def __len__(self):
            return 100_001

        def close(self):
            return None

    class _Universe:
        def __init__(self, *_args):
            self.trajectory = _Trajectory()

    monkeypatch.setitem(sys.modules, "MDAnalysis", SimpleNamespace(Universe=_Universe))
    result = sa.choose_analysis_sampling(
        tmp_path / "md.tpr",
        tmp_path / "md.xtc",
        5000,
    )
    assert result["frame_stride"] == 21
    assert result["estimated_analyzed_frames"] == 4762
    all_frames = sa.choose_analysis_sampling(
        tmp_path / "md.tpr", tmp_path / "md.xtc", 0,
    )
    assert all_frames["frame_stride"] == 1
    assert all_frames["estimated_analyzed_frames"] == 100_001


def test_ammonium_is_not_misclassified_as_ligand(tmp_path):
    path = tmp_path / "ammonium.gro"
    rows = [
        _line(1, "ALA", "CA", 1, 0.0, 0.0, 0.0),
        _line(2, "NH4", "N", 2, 1.0, 1.0, 1.0),
        _line(3, "LIG", "C1", 3, 1.2, 1.0, 1.0),
    ]
    path.write_text(
        "synthetic\n3\n%s\n   3.0 3.0 3.0\n" % "\n".join(rows),
        encoding="utf-8",
    )
    assert sa.detect_ligand_resnames(path) == ["LIG"]


# --- integration with an injected fake runner -------------------------------

def _line(resid, resname, atom, num, x, y, z):
    return f"{resid:5d}{resname:<5s}{atom:>5s}{num:5d}{x:8.3f}{y:8.3f}{z:8.3f}"


def _synthetic_gro() -> str:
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


class _FakeRunner:
    """Duck-typed CommandRunner: fabricates expected outputs so orchestration runs."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(),
            env=None, timeout=None, allow_failure=False):
        self.calls.append([str(item) for item in command])
        missing = [str(p) for p in required_inputs if not Path(p).is_file()]
        assert not missing, f"required input missing: {missing}"
        Path(cwd).mkdir(parents=True, exist_ok=True)
        for out in expected_outputs:
            path = Path(out)
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.suffix.lower() == ".xvg":
                if "pc1_pc2" in path.name:  # 3-column projection for basin analysis
                    lines = [f"{i} {(-1.5 if i % 2 else 1.6):.3f} {(-1.4 if i % 2 else 1.5):.3f}" for i in range(200)]
                    path.write_text("@ title t\n" + "\n".join(lines) + "\n", encoding="utf-8")
                else:
                    path.write_text('@    xaxis  label "Time (ps)"\n0 0.10\n10 0.20\n20 0.25\n', encoding="utf-8")
            else:
                path.write_bytes(b"x")
        return SimpleNamespace(command=tuple(map(str, command)), returncode=0, stdout="", stderr="", cwd=Path(cwd))


def _fake_trusted_report(output_root, *_args, result_snapshot=None, **_kwargs):
    """A complete publication fixture, independent of optional PDF plotting."""
    report_dir = Path(output_root) / "report"
    report_dir.mkdir(parents=True, exist_ok=True)
    identity = {name: getattr(result_snapshot, name) for name in (
        "run_id", "execution_id", "result_set_digest",
    )}
    payload = dict(identity)
    for key, name in (
        ("markdown", "MD_analysis_report.md"), ("html", "MD_analysis_report.html"),
        ("pdf", "MD_analysis_report.pdf"), ("trace", "MD_analysis_report_trace.json"),
        ("manifest", "report_manifest.json"),
    ):
        path = report_dir / name
        path.write_text(json.dumps(identity), encoding="utf-8")
        payload[key] = str(path)
    return payload


def test_run_standalone_analysis_end_to_end(tmp_path, monkeypatch):
    # Keep orchestration coverage independent of optional native plotting
    # libraries in the installer-repair test environment.
    def fake_plot(_source, output_base, **_kwargs):
        output = Path(output_base).with_suffix(".png")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"png")
        return [output]

    monkeypatch.setattr(sa, "plot_xvg", fake_plot)
    monkeypatch.setattr(sa, "plot_pca_projection", fake_plot)
    monkeypatch.setattr(sa, "plot_distribution", fake_plot)
    monkeypatch.setattr(
        sa,
        "generate_scientific_report",
        _fake_trusted_report,
    )
    from analysis import energy_landscape

    monkeypatch.setattr(
        energy_landscape,
        "analyze_energy_landscape",
        lambda *_args, **_kwargs: {
            "basins": [{"id": 1}],
            "outputs": [],
            "warnings": [],
        },
    )
    gro = tmp_path / "system.gro"
    gro.write_text(_synthetic_gro(), encoding="utf-8")
    tpr = tmp_path / "system.tpr"
    tpr.write_bytes(b"x")
    xtc = tmp_path / "traj.xtc"
    xtc.write_bytes(b"x")

    inputs = sa.discover_inputs([tpr, xtc, gro])  # no EDR -> energy is skipped, not failed
    assert inputs.topology == tpr and inputs.coordinates == gro

    runner = _FakeRunner()
    messages: list[str] = []
    summary = sa.run_standalone_analysis(
        inputs, tmp_path / "out", ["rmsd", "rmsf", "pca", "free_energy_basins"],
        gmx="gmx", runner=runner, progress=messages.append,
        # Orchestration-only fixture: first-frame RMSD needs a real trajectory,
        # so keep RMSD on the simulated ``gmx rms`` TPR route here.
        rmsd_reference_mode="tpr",
        max_analysis_frames=0,
    )
    assert (tmp_path / "out" / "analysis_summary.json").is_file()
    assert summary["produced"], "no analyses were produced"
    assert summary["csv_files"], "no CSV exports were written"
    # PCA projection was fabricated with two wells, so basins should resolve.
    assert summary["free_energy_basins"].get("basins")
    assert messages and any("完成" in m for m in messages)
    # energy extraction skipped cleanly because no EDR was provided.
    assert any("no EDR" in w or "EDR" in w for w in summary["warnings"])
    standard_figures = [
        item for item in summary["figure_records"]
        if str(item.get("source", "")).startswith(
            str(tmp_path / "out" / "analysis")
        )
    ]
    assert standard_figures
    assert all(item.get("provenance") for item in standard_figures)
    assert all(item.get("analysis_outcome") for item in standard_figures)
    assert summary["analysis_outcomes"]
    assert summary["provenance"]


def test_animation_xdr_failure_keeps_numeric_report_pipeline_running(tmp_path, monkeypatch):
    def fake_plot(_source, output_base, **_kwargs):
        output = Path(output_base).with_suffix(".png")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"png")
        return [output]

    monkeypatch.setattr(sa, "plot_xvg", fake_plot)
    monkeypatch.setattr(sa, "plot_distribution", fake_plot)
    monkeypatch.setattr(
        sa,
        "generate_scientific_report",
        _fake_trusted_report,
    )
    from analysis import animation as animation_module
    from analysis.animation import AnimationUnavailable

    def broken_animation(topology, trajectory, output_dir, **_kwargs):
        raise AnimationUnavailable(
            "frame-scan", topology, trajectory, "XDR read error = notfound",
        )

    monkeypatch.setattr(
        animation_module, "generate_trajectory_animation", broken_animation,
    )
    from analysis import energy_landscape
    monkeypatch.setattr(
        energy_landscape,
        "analyze_energy_landscape",
        lambda *_args, **_kwargs: {"basins": [], "outputs": [], "warnings": []},
    )
    gro = tmp_path / "system.gro"
    gro.write_text(_synthetic_gro(), encoding="utf-8")
    tpr = tmp_path / "system.tpr"
    tpr.write_bytes(b"x")
    xtc = tmp_path / "traj.xtc"
    xtc.write_bytes(b"x")

    summary = sa.run_standalone_analysis(
        sa.discover_inputs([tpr, xtc, gro]),
        tmp_path / "out",
        ["rmsd", "trajectory_animation"],
        runner=_FakeRunner(),
        rmsd_reference_mode="tpr",
        max_analysis_frames=0,
    )

    diagnostic = tmp_path / "out" / "animation" / "trajectory_animation.json"
    assert diagnostic.is_file()
    payload = json.loads(diagnostic.read_text(encoding="utf-8"))
    assert payload["status"] == "unavailable"
    assert payload["stage"] == "frame-scan"
    assert "XDR read error" in payload["error"]
    assert summary["trajectory_animation"]["status"] == "unavailable"
    assert Path(summary["report"]["markdown"]).is_file()
    assert summary["report"]["result_set_digest"] == summary["result_set_digest"]
    assert any("动画已跳过" in warning for warning in summary["warnings"])
    assert summary["produced"]


def test_single_frame_capability_skips_dynamic_commands_but_keeps_rg(tmp_path, monkeypatch):
    original_sampling = sa.choose_analysis_sampling

    def one_frame_sampling(*args, **kwargs):
        result = original_sampling(*args, **kwargs)
        result.update({
            "selected_interval_frames": 1,
            "source_interval_frame_count": 1,
            "estimated_analyzed_frames": 1,
            "estimated_output_frames": 1,
        })
        return result

    class OneFrameRunner(_FakeRunner):
        def run(self, command, **kwargs):
            result = super().run(command, **kwargs)
            for output in kwargs.get("expected_outputs", ()):
                path = Path(output)
                if path.suffix.lower() == ".xvg":
                    path.write_text('@ xaxis  label "Time (ps)"\n1 1.989\n', encoding="utf-8")
            return result

    def fake_plot(_source, output_base, **_kwargs):
        output = Path(output_base).with_suffix(".png")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"png")
        return [output]

    monkeypatch.setattr(sa, "choose_analysis_sampling", one_frame_sampling)
    monkeypatch.setattr(sa, "plot_xvg", fake_plot)
    monkeypatch.setattr(sa, "generate_scientific_report", _fake_trusted_report)
    monkeypatch.setattr(sa, "probe_analysis_features", lambda *_a, **_k: {
        "features": {"gyrate_backend": "legacy", "gyrate_command": "gyrate", "gromacs_version": "2020.3"},
    })
    gro = tmp_path / "system.gro"
    gro.write_text(_synthetic_gro(), encoding="utf-8")
    tpr = tmp_path / "system.tpr"
    tpr.write_bytes(b"x")
    xtc = tmp_path / "traj.xtc"
    xtc.write_bytes(b"x")
    runner = OneFrameRunner()
    selected = [
        "rmsd", "rmsf", "gyration", "pca", "clustering", "dccm",
        "free_energy_landscape", "free_energy_basins", "trajectory_animation",
    ]
    summary = sa.run_standalone_analysis(
        sa.discover_inputs([tpr, xtc, gro]), tmp_path / "out", selected,
        runner=runner, rmsd_reference_mode="first_analyzed_frame",
        max_analysis_frames=0,
    )
    subcommands = [call[1] for call in runner.calls if len(call) > 1]
    assert "gyrate" in subcommands, subcommands
    assert not {"rms", "rmsf", "covar", "anaeig", "cluster"} & set(subcommands)
    assert summary["trajectory_animation"]["status"] == "NOT_APPLICABLE"
    assert summary["not_applicable_analyses"]["pca"]["reason"] == "INSUFFICIENT_TEMPORAL_FRAMES"
    assert summary["not_applicable_analyses"]["rmsd"]["reason"] == "SINGLE_FRAME_TRIVIAL_SELF_REFERENCE"
    assert "gyration" in summary["realized_analyses"]
    assert any(item["analysis"] == "gyration" and item["status"] == "produced"
               for item in summary["analysis_outcomes"])
    assert any(item["analysis"] == "pca" and item["status"] == "not-applicable"
               for item in summary["analysis_outcomes"])
    assert summary["produced"]


def test_run_standalone_rejects_incomplete_inputs(tmp_path):
    (tmp_path / "only.xtc").write_bytes(b"x")
    inputs = sa.discover_inputs([tmp_path])
    with pytest.raises(sa.StandaloneAnalysisError):
        sa.run_standalone_analysis(inputs, tmp_path / "out", ["rmsd"], runner=_FakeRunner())


def test_contacts_can_run_without_enabling_com_distance(tmp_path, monkeypatch):
    def fake_plot(_source, output_base, **_kwargs):
        output = Path(output_base).with_suffix(".png")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"png")
        return [output]

    monkeypatch.setattr(sa, "plot_xvg", fake_plot)
    monkeypatch.setattr(sa, "plot_distribution", fake_plot)
    monkeypatch.setattr(
        sa,
        "generate_scientific_report",
        _fake_trusted_report,
    )
    gro = tmp_path / "system.gro"
    gro.write_text(_synthetic_gro(), encoding="utf-8")
    tpr = tmp_path / "system.tpr"
    tpr.write_bytes(b"x")
    xtc = tmp_path / "traj.xtc"
    xtc.write_bytes(b"x")
    runner = _FakeRunner()
    sa.run_standalone_analysis(
        sa.discover_inputs([tpr, xtc, gro]),
        tmp_path / "out",
        ["contacts"],
        runner=runner,
        max_analysis_frames=0,
    )
    subcommands = [call[1] for call in runner.calls if len(call) > 1]
    assert "mindist" in subcommands
    assert "distance" not in subcommands
