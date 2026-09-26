"""Regression coverage for precise, evidence-backed figure descriptions."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from analysis.pipeline import _figure_reporting_context
from analysis.scientific_report import (
    _capability_rows,
    _compact_warning,
    analyze_figure,
    build_figure_metadata,
)


def _xvg(
    path: Path,
    rows: list[tuple[float, ...]],
    *,
    title: str,
    xlabel: str,
    ylabel: str,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'@ title "{title}"\n'
        f'@ xaxis  label "{xlabel}"\n'
        f'@ yaxis  label "{ylabel}"\n'
        + "\n".join(" ".join(str(value) for value in row) for row in rows)
        + "\n",
        encoding="utf-8",
    )
    return path


def _context() -> dict[str, object]:
    return {
        "topology": "md.tpr",
        "receptor_group": "Protein",
        "receptor_component_ids": ["component_1"],
        "receptor_name": "蛋白受体",
        "ligand_groups": ["Ligand_L01", "Ligand_NH4"],
        "primary_ligand_group": "Ligand_L01",
        "ligand_component_ids": {
            "Ligand_L01": "component_2",
            "Ligand_NH4": "component_3",
        },
        "ligand_names": {
            "Ligand_L01": "L01",
            "Ligand_NH4": "NH4",
        },
        "trajectory_fit_selection": "Backbone",
        "time_range": {"start_ns": 10.0, "end_ns": 20.0},
    }


def test_final_report_does_not_recompute_legacy_figure_values(tmp_path: Path) -> None:
    from workflow.reporting import generate_report
    source = tmp_path / 'analysis/rmsd/receptor_backbone.xvg'
    source.parent.mkdir(parents=True)
    source.write_text('0 987654\n1000 987654\n', encoding='utf-8')
    markdown, _ = generate_report(tmp_path, {})
    text = markdown.read_text(encoding='utf-8')
    assert 'LEGACY_UNVERIFIED' in text
    assert '987654' not in text


def test_ligand_pair_caption_names_exact_group_component_and_reference(tmp_path: Path) -> None:
    source = _xvg(
        tmp_path / "rmsd" / "ligand_l01_after_protein_fit.xvg",
        [(index * 1000.0, 0.20 + index * 0.002) for index in range(20)],
        title="Ligand RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
    )
    analysis = analyze_figure({
        "source": str(source),
        "kind": "timeseries",
        "_report_context": _context(),
    })
    metadata = analysis["figure_metadata"]
    assert metadata["object_a"]["name"] == "L01"
    assert metadata["object_a"]["component_id"] == "component_2"
    assert metadata["object_a"]["selection"] == "Ligand_L01"
    assert metadata["object_b"]["role"] == "参考构象"
    assert "对象A：L01" in analysis["caption"]
    # A record without reference evidence must not be labelled as TPR.
    assert "对象B：L01的旧版未记录参考姿势" in analysis["caption"]
    assert "拟合对象=Backbone" in analysis["caption"]
    assert "0–19 ns（由数值文件实测）" in analysis["caption"]
    assert "不单独证明解离" in analysis["analysis"]


def test_reference_caption_follows_recorded_reference_mode(tmp_path: Path) -> None:
    source = _xvg(
        tmp_path / "rmsd" / "ligand_l01_after_protein_fit.xvg",
        [(index * 1000.0, 0.20 + index * 0.002) for index in range(20)],
        title="Ligand RMSD", xlabel="Time (ps)", ylabel="RMSD (nm)",
    )

    def caption(reference_mode, reference=None):
        context = dict(_context())
        record = {"source": str(source), "kind": "timeseries", "_report_context": context}
        if reference_mode is not None:
            context["rmsd_reference_mode"] = reference_mode
        if reference is not None:
            record["provenance"] = {"reference": reference}
        return analyze_figure(record)["caption"]

    assert "分析区间第一帧参考姿势" in caption("first_analyzed_frame")
    assert "TPR 参考姿势" in caption("tpr")
    assert "分析区间第一帧参考姿势" in caption(
        None, {"definition": "effective trajectory frame[0]; dataset-local"}
    )
    assert "旧版未记录参考姿势" in caption(None, {"definition": "未记录"})
    assert "TPR 参考姿势" in caption(
        None, {"definition": "reference coordinates embedded in the input TPR"}
    )


def test_pair_metrics_identify_nh4_as_object_b_without_guessing(tmp_path: Path) -> None:
    source = _xvg(
        tmp_path / "contacts" / "receptor_ligand_nh4_contact_count.xvg",
        [(index * 1000.0, float(index % 3)) for index in range(20)],
        title="Contacts",
        xlabel="Time (ps)",
        ylabel="Contacts",
    )
    analysis = analyze_figure({
        "source": str(source),
        "kind": "timeseries",
        "_report_context": _context(),
    })
    metadata = analysis["figure_metadata"]
    assert metadata["object_a"]["component_id"] == "component_1"
    assert metadata["object_a"]["selection"] == "Protein"
    assert metadata["object_b"]["name"] == "NH4"
    assert metadata["object_b"]["component_id"] == "component_3"
    assert metadata["object_b"]["selection"] == "Ligand_NH4"
    # The legacy fixture has no per-output provenance; do not invent a
    # universal numeric cutoff. New outputs record the configured value.
    assert metadata["selections"]["cutoff"] == "provenance-recorded heavy-atom cutoff"
    assert "不是相互作用能" in analysis["analysis"]


def test_complex_figures_report_exact_v10_selection_semantics(tmp_path: Path) -> None:
    for directory, expected_title, expected_selection, expected_components in (
        ("rmsd", "legacy Complex", "Complex", "component_1, component_2"),
        ("gyration", "legacy Complex", "Complex", "component_1, component_2"),
        ("sasa", "SASA", "Molecular_Complex", "component_1, component_2, component_3"),
    ):
        source = _xvg(
            tmp_path / directory / "complex.xvg",
            [(index * 1000.0, 0.2 + index * 0.001) for index in range(20)],
            title="Complex",
            xlabel="Time (ps)",
            ylabel="Value (nm)",
        )
        analysis = analyze_figure({
            "source": str(source),
            "_report_context": _context(),
        })
        assert expected_title in analysis["title"]
        assert analysis["figure_metadata"]["object_a"]["selection"] == expected_selection
        assert f"组件ID：{expected_components}" in analysis["caption"]


def test_eigenvalue_spectrum_and_clusters_are_not_time_series(tmp_path: Path) -> None:
    eigenvalues = _xvg(
        tmp_path / "pca" / "eigenval.xvg",
        [(1, 4.0), (2, 2.0), (3, 1.0), (4, 0.5)],
        title="Covariance matrix eigenvalues",
        xlabel="Eigenvector index",
        ylabel="Eigenvalue (nm^2)",
    )
    eigen = analyze_figure({"source": str(eigenvalues), "_report_context": _context()})
    assert eigen["kind"] == "pca_eigenvalues"
    assert eigen["statistical_basis"] == "eigenmodes"
    assert eigen["stability"] is None
    assert "横轴为特征向量序号，不是时间" in eigen["analysis"]
    assert "PC1+PC2" in eigen["analysis"]

    clusters = _xvg(
        tmp_path / "clustering" / "cluster_sizes.xvg",
        [(1, 60), (2, 30), (3, 10)],
        title="Cluster sizes",
        xlabel="Cluster #",
        ylabel="Structures",
    )
    cluster = analyze_figure({"source": str(clusters), "_report_context": _context()})
    assert cluster["statistical_basis"] == "clusters"
    assert cluster["stability"] is None
    assert "最大簇编号 1" in cluster["analysis"]
    assert "不执行稳定性/漂移判断" in cluster["analysis"]


def test_pca_projection_reports_coordinate_coverage_not_time_transition(tmp_path: Path) -> None:
    projection = _xvg(
        tmp_path / "pca" / "pc1_pc2.xvg",
        [(-2.0, -1.0), (-1.0, 0.5), (0.5, 1.5), (2.0, 0.0)],
        title="2D projection",
        xlabel="PC1",
        ylabel="PC2",
    )
    analysis = analyze_figure({"source": str(projection), "_report_context": _context()})
    assert analysis["kind"] == "pca"
    assert analysis["statistical_basis"] == "sampled_conformations"
    assert analysis["stability"] is None
    assert "PC1 范围 -2–2" in analysis["analysis"]
    assert "不能给出状态转移发生时间" in analysis["analysis"]


def test_rmsf_reports_positions_without_frame_uncertainty(tmp_path: Path) -> None:
    source = _xvg(
        tmp_path / "rmsf" / "receptor_residue.xvg",
        [(10, 0.10), (11, 0.35), (12, 0.20), (13, 0.50)],
        title="Residue RMSF",
        xlabel="Residue",
        ylabel="RMSF (nm)",
    )
    analysis = analyze_figure({"source": str(source), "_report_context": _context()})
    assert analysis["statistical_basis"] == "residue_or_atom_positions"
    assert analysis["stability"] is None
    assert "数值最高的三个横轴位置" in analysis["analysis"]
    assert "13（0.5 nm）" in analysis["analysis"]
    assert "不能单独归因于配体" in analysis["analysis"]


def test_rg_sasa_hbond_and_distance_use_metric_specific_limits(tmp_path: Path) -> None:
    cases = [
        (
            "gyration/receptor.xvg", "Radius of gyration", "Rg (nm)",
            "Rg 只描述整体质量分布/紧凑性",
        ),
        (
            "sasa/ligand_l01.xvg", "SASA", "Area (nm^2)",
            "总 SASA 不区分具体口袋",
        ),
        (
            "hbond/receptor_ligand_l01_count.xvg", "Hydrogen bonds", "Number",
            "不是逐氢键占有率或寿命",
        ),
        (
            "distance/receptor_ligand_l01_com.xvg", "COM distance", "Distance (nm)",
            "不是指定反应原子距离",
        ),
    ]
    for relative, title, ylabel, expected in cases:
        source = _xvg(
            tmp_path / relative,
            [(index * 1000.0, 0.2 + (index % 4) * 0.1) for index in range(20)],
            title=title,
            xlabel="Time (ps)",
            ylabel=ylabel,
        )
        analysis = analyze_figure({
            "source": str(source),
            "_report_context": _context(),
        })
        assert analysis["statistical_basis"] == "time_series"
        assert "均值" in analysis["analysis"]
        assert "范围" in analysis["analysis"]
        assert "95% 区间" in analysis["analysis"]
        assert expected in analysis["analysis"]


def test_fel_uses_only_supplied_basin_values_and_rejects_binding_claim(tmp_path: Path) -> None:
    projection = _xvg(
        tmp_path / "pca" / "pc1_pc2.xvg",
        [(-1.0, -0.5), (-0.8, -0.4), (1.0, 0.7), (1.2, 0.8)],
        title="2D projection",
        xlabel="PC1",
        ylabel="PC2",
    )
    analysis = analyze_figure({
        "source": str(projection),
        "kind": "free_energy_landscape",
        "basins": [{
            "rank": 1,
            "population": 0.75,
            "delta_g_kj_mol": 0.0,
        }],
        "_report_context": _context(),
    })
    assert "占比约 75.0%" in analysis["analysis"]
    assert "ΔG=0 kJ/mol" in analysis["analysis"]
    assert "不是结合自由能" in analysis["analysis"]
    without_basins = analyze_figure({
        "source": str(projection),
        "kind": "free_energy_landscape",
        "_report_context": _context(),
    })
    assert "不虚构盆地数" in without_basins["analysis"]


def test_dccm_matrix_has_numeric_summary_and_noncausal_limit(tmp_path: Path) -> None:
    covariance = np.eye(6)
    covariance[0:3, 3:6] = np.eye(3) * 0.5
    covariance[3:6, 0:3] = np.eye(3) * 0.5
    source = tmp_path / "dccm" / "calpha_covariance.dat"
    source.parent.mkdir(parents=True)
    np.savetxt(source, covariance)
    analysis = analyze_figure({
        "source": str(source),
        "kind": "dccm",
        "_report_context": _context(),
    })
    assert analysis["statistical_basis"] == "matrix_cells"
    assert analysis["derived_summary"]["rows"] == 2
    assert "平均绝对相关系数" in analysis["analysis"]
    assert "不能据此推断动态通信的方向或因果" in analysis["analysis"]
    assert "均值未提取" not in analysis["analysis"]


def test_legacy_metadata_is_accepted_and_unknowns_remain_explicit(tmp_path: Path) -> None:
    source = _xvg(
        tmp_path / "distance" / "receptor_ligand_l01_com.xvg",
        [(0, 0.5), (1000, 0.6)],
        title="Distance",
        xlabel="Time (ps)",
        ylabel="Distance (nm)",
    )
    metadata = build_figure_metadata({
        "source": str(source),
        "object_a": "legacy receptor",
        "atom_selection": "legacy selection text",
    })
    assert metadata["schema_version"] == 2
    assert metadata["object_a"]["name"] == "legacy receptor"
    assert metadata["object_b"]["selection"] == "Ligand_L01"
    assert metadata["selections"]["legacy_atom_selection"] == "legacy selection text"
    assert "旧版元数据未记录" in metadata["reference"]["trajectory_preprocessing"]


def test_capability_rows_distinguish_not_applicable_and_upstream_missing() -> None:
    rows = _capability_rows(
        {"energy": "md.edr"},
        ["hbond", "residue_contact_matrix", "free_energy_landscape"],
        ["analysis/contacts/residue_mean_smallest_distance.xpm"],
        [
            "receptor-Ligand_L01 hydrogen bonds skipped: "
            "the selected ligand group has no detectable donor or acceptor atoms",
            "PCA projection: Missing optional output: pc1_pc2.xvg",
        ],
    )
    lookup = {row["analysis"]: row for row in rows}
    assert lookup["hbond"]["status"].startswith("不适用/已跳过")
    assert "化学组成" in lookup["hbond"]["missing_or_reason"]
    assert lookup["residue_contact_matrix"]["status"] == "完成"
    assert "上游 Backbone PCA 投影缺失" in lookup["free_energy_landscape"]["missing_or_reason"]


def test_gromacs_banner_is_compacted_but_error_is_retained() -> None:
    warning = _compact_warning(
        "PCA covariance:\n"
        "GROMACS: gmx covar, version 2025.1\n"
        "Executable: C:/gromacs/bin/gmx.exe\n"
        "-------------------------------------------------------\n"
        "Fatal error: Selection group Backbone was not found\n"
        "For more information and tips for troubleshooting, please check the manual"
    )
    assert "Selection group Backbone was not found" in warning
    assert "Executable" not in warning
    assert "For more information" not in warning
    assert len(warning) < 200


def test_pipeline_context_maps_residue_group_to_configured_component() -> None:
    context = _figure_reporting_context(
        {
            "components": {
                "proteins": ["component_1"],
                "ligands": ["component_2"],
                "ligand_identities": {
                    "component_2": {
                        "component_label": "ATP chain B",
                        "residue_names": ["ATP"],
                    }
                },
            }
        },
        {"Protein": 1, "Backbone": 2, "Ligand_ATP": 3},
        ["Ligand_ATP"],
        topology=Path("md.tpr"),
        start_ns=5.0,
        end_ns=25.0,
    )
    assert context["receptor_component_ids"] == ["component_1"]
    assert context["ligand_component_ids"]["Ligand_ATP"] == "component_2"
    assert context["ligand_names"]["Ligand_ATP"] == "ATP chain B"
    assert context["trajectory_fit_selection"] == "Backbone"
