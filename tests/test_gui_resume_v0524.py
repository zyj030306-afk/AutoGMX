"""Visual existing-project resume regressions for 0.5.24."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GUI_SOURCE = (ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")


def test_home_page_exposes_existing_project_resume() -> None:
    assert 'QPushButton("继续已有项目…")' in GUI_SOURCE
    assert '"选择已有 AutoGMX 项目配置"' in GUI_SOURCE
    assert "load_config(config_path)" in GUI_SOURCE
    assert "项目输出目录不存在" in GUI_SOURCE


def test_resume_uses_qprocess_and_existing_checkpoint_workflow() -> None:
    assert 'str(ROOT / "md_workflow.py"), "resume", "--config", str(config_path)' in GUI_SOURCE
    assert "self.resume_process.setProcessChannelMode(QProcess.MergedChannels)" in GUI_SOURCE
    assert "collect_simulation_progress(" in GUI_SOURCE
    assert "预计剩余" in GUI_SOURCE
    assert "若存在生产期 .cpt，将从检查点继续" in GUI_SOURCE
    assert "shell=True" not in GUI_SOURCE


def test_resume_failure_opens_generated_diagnostic_without_overwriting_results() -> None:
    assert 'project_root / "reports" / "error_report.md"' in GUI_SOURCE
    assert "已保留原始轨迹和检查点" in GUI_SOURCE
    assert "QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))" in GUI_SOURCE

