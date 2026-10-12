"""Readable scientific PDF and the analysis GUI's report-path contract."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from analysis import scientific_report


def _row(**changes):
    row = {
        'title': '蛋白 RMSD', 'caption': '蛋白骨架位移图',
        'result_key': 'rmsd::receptor_backbone', 'status': 'SUCCESS',
        'analysis': '冻结统计均值 0.2786 nm', 'meaning': '偏移不等于活性变化',
        'related': '结合 RMSF', 'caution': '单条轨迹不代表独立重复',
        'evidence_text': 'RAW_JSON_SENTINEL', 'sampling': None,
        'artifact_ids': [], 'reason': '', 'warnings': '',
    }
    row.update(changes)
    return row


def test_pdf_uses_readable_analysis_not_json(monkeypatch, tmp_path):
    pytest.importorskip('matplotlib')
    from matplotlib.axes import Axes

    texts = []
    original = Axes.text

    def capture(self, x, y, value, *args, **kwargs):
        texts.append(str(value))
        return original(self, x, y, value, *args, **kwargs)

    monkeypatch.setattr(Axes, 'text', capture)
    output = tmp_path / 'report.pdf'
    assert scientific_report._write_pdf(output, [{}], [_row()], {}) is None
    assert output.read_bytes().startswith(b'%PDF')
    visible = '\n'.join(texts)
    assert '冻结统计均值' in visible
    assert '偏移不等于活性变化' in visible
    assert '结合 RMSF' in visible
    assert '单条轨迹不代表独立重复' in visible
    assert 'RAW_JSON_SENTINEL' not in visible


def test_pdf_paginates_long_cjk_and_unbroken_warning(monkeypatch, tmp_path):
    pytest.importorskip('matplotlib')
    from matplotlib.backends.backend_pdf import PdfPages

    pages = []
    original = PdfPages.savefig

    def capture(self, figure, *args, **kwargs):
        pages.append('\n'.join(str(text.get_text()) for axis in figure.axes
                               for text in axis.texts))
        return original(self, figure, *args, **kwargs)

    monkeypatch.setattr(PdfPages, 'savefig', capture)
    analysis = '这是需要正确换行与分页的中文科学结果。' * 180
    final = 'WARNING_FINAL_PAGE_SENTINEL'
    warning = 'W' * 750 + final
    output = tmp_path / 'long.pdf'
    assert scientific_report._write_pdf(
        output, [{}], [_row(analysis=analysis, caution=warning)], {},
    ) is None
    assert len(re.findall(rb'/Type\s*/Page\b', output.read_bytes())) > 2
    assert final in re.sub(r'\s+', '', pages[-1])
    assert warning in re.sub(r'\s+', '', ''.join(pages))


def test_pdf_wraps_and_paginates_long_cover_fields(monkeypatch, tmp_path):
    pytest.importorskip('matplotlib')
    from matplotlib.backends.backend_pdf import PdfPages

    pages = []
    original = PdfPages.savefig

    def capture(self, figure, *args, **kwargs):
        pages.append(str(figure.texts[2].get_text()))
        return original(self, figure, *args, **kwargs)

    monkeypatch.setattr(PdfPages, 'savefig', capture)
    path = 'T' * 850 + 'PATH_END'
    legacy = '旧版证据尚未验证，不能给出科学结论。' * 220 + 'COVER_FINAL_SENTINEL'
    output = tmp_path / 'long-cover.pdf'
    assert scientific_report._write_pdf(output, [], [], {
        'report_identity': {'run_id': 'R' * 400 + 'RUN_END'},
        'trajectory': path, 'topology_tpr': 'P' * 700 + 'TOPOLOGY_END',
        'legacy_warning': legacy,
    }) is None
    assert len(re.findall(rb'/Type\s*/Page\b', output.read_bytes())) >= 2
    joined = re.sub(r'\s+', '', ''.join(pages))
    assert path in joined
    assert legacy in joined
    assert 'RUN_END' in joined and 'TOPOLOGY_END' in joined
    assert 'COVER_FINAL_SENTINEL' in joined


def test_missing_required_glyph_warns_without_replacing_prior_pdf(monkeypatch, tmp_path):
    pytest.importorskip('matplotlib')
    output = tmp_path / 'report.pdf'
    output.write_bytes(b'previous validated report')
    monkeypatch.setattr(scientific_report, '_pdf_font_for_text',
                        lambda _texts: None, raising=False)
    warning = scientific_report._write_pdf(output, [{}], [_row()], {})
    assert warning and ('字体' in warning or '字形' in warning)
    assert output.read_bytes() == b'previous validated report'


def test_report_does_not_advertise_stale_pdf_after_font_failure(monkeypatch, tmp_path):
    pytest.importorskip('matplotlib')
    first = scientific_report.generate_scientific_report(tmp_path, {}, [], {}, [])
    prior = Path(first['pdf']).read_bytes()
    monkeypatch.setattr(scientific_report, '_pdf_font_for_text', lambda _texts: None)
    second = scientific_report.generate_scientific_report(tmp_path, {}, [], {}, [])
    assert second['pdf'] is None
    assert any('字体' in item or '字形' in item for item in second['warnings'])
    assert Path(first['pdf']).read_bytes() == prior


def test_standalone_font_failure_rolls_back_previous_publication(monkeypatch, tmp_path):
    pytest.importorskip('matplotlib')
    from test_analysis_trust_standalone_v0614 import (
        _TrustRunner, _bundle_bytes, _patch_coordinator, _project,
    )
    from analysis import standalone

    _patch_coordinator(monkeypatch, report=False)
    # The trust fixture uses synthetic XTC bytes. Skip unrelated trajectory
    # frame inspection while still exercising the real report transaction.
    monkeypatch.setattr(standalone, 'choose_analysis_sampling', lambda *_a, **_k: {
        'mode': 'full', 'requested_max_frames': 0,
        'original_total_frames': None, 'original_frames': None,
        'selected_interval_frames': None, 'source_interval_frame_count': None,
        'frame_stride': 1, 'estimated_analyzed_frames': None,
        'estimated_output_frames': None, 'start_ps': None, 'end_ps': None,
        'trajectory_start_ps': None, 'trajectory_end_ps': None,
        'warning': None, 'inspection_method': 'synthetic fixture',
        'cache_hit': False,
    })
    inputs, *_ = _project(tmp_path)
    root = tmp_path / 'out'
    standalone.run_standalone_analysis(inputs, root, ['pca'], runner=_TrustRunner())
    before = _bundle_bytes(root)
    monkeypatch.setattr(scientific_report, '_pdf_font_for_text', lambda _texts: None)
    (tmp_path / 'traj.xtc').write_bytes(b'trajectory-v2')
    with pytest.raises(ValueError, match='Trusted report PDF is unavailable or unreadable'):
        standalone.run_standalone_analysis(inputs, root, ['pca'], runner=_TrustRunner())
    assert _bundle_bytes(root) == before


def test_analysis_gui_opens_html_from_completed_summary(monkeypatch, tmp_path):
    pytest.importorskip('PySide6')
    from PySide6.QtGui import QDesktopServices
    from selected_residue_v0601_helpers import make_analysis_page

    html = tmp_path / 'named-report.html'
    html.write_text('<html>readable report</html>', encoding='utf-8')
    opened = []
    monkeypatch.setattr(QDesktopServices, 'openUrl', lambda url: opened.append(url.toLocalFile()) or True)
    page = make_analysis_page(monkeypatch)
    try:
        page._on_done({'report': {'html': str(html)}, 'plots': [], 'csv_files': [], 'warnings': []})
        assert page.open_analysis_report_button.isEnabled()
        page._open_analysis_report()
        assert [Path(item) for item in opened] == [html]
    finally:
        page.deleteLater()
