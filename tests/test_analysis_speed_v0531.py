"""Analysis-speed policy shared by standalone and post-MD analysis (0.5.31)."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_post_md_analysis_uses_the_same_uniform_sampling_policy() -> None:
    source = (ROOT / "analysis" / "pipeline.py").read_text(encoding="utf-8")
    assert "choose_analysis_sampling(" in source
    assert "frame_stride=int(sampling.get(" in source
    assert "analysis_sampling.json" in source
    assert '"sampling": sampling' in source


def test_production_mdrun_code_is_not_changed_by_analysis_sampling() -> None:
    source = (ROOT / "analysis" / "pipeline.py").read_text(encoding="utf-8")
    assert "mdrun" not in source
    assert "production_files(" in source


def test_analysis_ui_exposes_frame_cap_and_cpu_threads() -> None:
    source = (ROOT / "app" / "gui" / "main_window.py").read_text(
        encoding="utf-8",
    )
    assert "self.max_analysis_frames.setValue(5000)" in source
    assert "self.analysis_cpu_threads" in source
    assert "max_analysis_frames=self.max_analysis_frames" in source
    assert "analysis_cpu_threads=self.analysis_cpu_threads" in source
    assert 'config["analysis"]["cpu_threads"] = cpu_threads' in source


def test_sampling_is_disclosed_in_the_scientific_report() -> None:
    source = (ROOT / "analysis" / "scientific_report.py").read_text(
        encoding="utf-8",
    )
    assert "分析抽帧" in source
    assert "最大分析帧数设为 0（全部帧）" in source
