from pathlib import Path
import hashlib
import os
import shutil

import pytest

from analysis import plotting
from analysis.energy_landscape import analyze_energy_landscape, LandscapeError


def test_native_xtc_in_unicode_directory_can_render(tmp_path, monkeypatch):
    import MDAnalysis as mda
    from analysis.animation import generate_trajectory_animation

    universe = mda.Universe.empty(3, trajectory=True)
    universe.add_TopologyAttr('names', ['C1', 'C2', 'O1'])
    universe.add_TopologyAttr('resnames', ['LIG'])
    universe.add_TopologyAttr('resids', [1])
    universe.dimensions = [30, 30, 30, 90, 90, 90]
    universe.atoms.positions = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
    source = tmp_path / 'source.xtc'
    with mda.Writer(str(source), 3) as writer:
        for time in (0, 10, 20):
            universe.trajectory.ts.time = time
            writer.write(universe.atoms)
    directory = tmp_path / '中文目录'
    directory.mkdir()
    trajectory = directory / '轨迹.xtc'
    shutil.copy2(source, trajectory)
    topology = directory / '结构.gro'
    universe.atoms.write(str(topology))
    before = hashlib.sha256(trajectory.read_bytes()).hexdigest()
    # Keep the actual MP4 encoder; only reduce the static preview export cost.
    def preview(fig, base):
        path = base.with_suffix('.png')
        fig.savefig(path)
        return [path]
    monkeypatch.setattr(plotting, '_save_figure', preview)
    result = generate_trajectory_animation(topology, trajectory, directory / '动画', max_frames=2)
    assert Path(result['mp4']).stat().st_size > 0
    assert result['trajectory_frames'] == 3
    assert result['inputs']['trajectory']['path'] == str(trajectory.resolve())
    assert hashlib.sha256(trajectory.read_bytes()).hexdigest() == before


def test_two_column_surface_and_explicit_columns(tmp_path, monkeypatch):
    source = tmp_path / 'pc1_pc2.xvg'
    source.write_text('-2 -3\n-1 -2\n1 2\n2 3\n', encoding='utf-8')
    monkeypatch.setattr(plotting, '_save_figure', lambda fig, base: [base.with_suffix('.png')])
    assert plotting.free_energy_landscape(source, tmp_path / 'surface', 310)
    # Explicit coordinate choices must not be silently overridden by auto PCA handling.
    from analysis import energy_landscape
    monkeypatch.setattr(energy_landscape, 'plot_free_energy_surface', lambda *a, **k: [])
    result = analyze_energy_landscape(source, tmp_path / 'swapped', x_column=1, y_column=0, bins=3)
    assert result['basins'][0]['representative_time_ps'] is None
    with pytest.raises(LandscapeError):
        analyze_energy_landscape(source, tmp_path / 'invalid', x_column=0, y_column=9)


def test_pca_csv_does_not_label_pc1_as_time(tmp_path):
    from analysis.standalone import export_xvg_to_csv
    path = tmp_path / 'pc1_pc2.xvg'
    path.write_text('1 2\n3 4\n', encoding='utf-8')
    out = export_xvg_to_csv(path, tmp_path / 'coords.csv')
    assert out.read_text(encoding='utf-8').splitlines()[0] == 'PC1,PC2'
    insight = plotting.derive_figure_insight(path)
    assert [item['name'] for item in insight['series']] == ['PC1', 'PC2']
    assert 'no simulation time' in insight['interpretation_scope']


def test_distance_batch_uses_named_average_output(tmp_path):
    from test_analysis_upgrade_v0532 import _files, _groups, _options, RecordingRunner
    from analysis.standard import run_standard_analyses
    tpr, xtc, edr, index = _files(tmp_path)
    options = _options(distance=True)
    options['geometry_analysis_trajectory'] = str(tmp_path / 'md_center.xtc')
    options['gromacs_analysis_features']['distance_average_output'] = True
    class NativeLikeRunner(RecordingRunner):
        def run(self, command, **kwargs):
            if command[1] == 'distance' and '-sf' in command:
                assert '-oav' in command and '-oall' not in command
            return super().run(command, **kwargs)
    runner = NativeLikeRunner()
    result = run_standard_analyses('gmx', tpr, xtc, edr, index, tmp_path / 'out', _groups(), options, runner)
    assert result['distance_execution_mode'] == 'batch'
    assert len([c for c in runner.calls if c[1] == 'distance']) == 1


@pytest.mark.parametrize('status, expected', [('no-candidates', []), ('unknown-elements', ['hbond', 'hbond-legacy']), ('candidates', ['hbond', 'hbond-legacy'])])
def test_hbond_preflight_and_element_fallback(tmp_path, monkeypatch, status, expected):
    from test_analysis_standard_v0524 import _inputs, _HbondRunner
    from analysis import standard
    from analysis.standalone import ALL_ANALYSES
    monkeypatch.setattr(standard, '_hbond_element_status', lambda *args: {'Ligand_LIG': status})
    tpr, xtc, edr, index = _inputs(tmp_path)
    options = dict.fromkeys(ALL_ANALYSES, False)
    options['hbond'] = True
    options['geometry_analysis_trajectory'] = str(tmp_path / 'md_center.xtc')
    runner = _HbondRunner('Selection has no donors AND has no acceptors')
    result = standard.run_standard_analyses('gmx', tpr, xtc, edr, index, tmp_path / 'out',
        {'Protein': 1, 'Backbone': 2, 'Ligand_LIG': 3}, options, runner)
    assert [call[1] for call in runner.calls if call[1].startswith('hbond')] == expected
    hbond = next(item for item in result['analysis_outcomes'] if item['analysis'] == 'hbond')
    assert hbond['status'] == ('not-applicable' if not expected else 'produced')


def test_hbond_preflight_never_guesses_elements(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from MDAnalysis.topology.TPRParser import TPRParser
    from analysis.standard import _hbond_element_status
    monkeypatch.setattr(TPRParser, 'parse', lambda self: SimpleNamespace(
        n_atoms=4, elements=SimpleNamespace(values=['C', 'H', '', 'O'])))
    index = tmp_path / 'index.ndx'
    index.write_text('[ Ligand_CH ]\n1 2\n[ Ligand_unknown ]\n1 3\n[ Ligand_O ]\n1 4\n')
    assert _hbond_element_status(tmp_path / 'fake.tpr', index) == {
        'Ligand_CH': 'no-candidates', 'Ligand_unknown': 'unknown-elements', 'Ligand_O': 'candidates'}


def test_native_aliases_close_on_exception(tmp_path):
    from analysis.reader_paths import native_reader_paths
    path = tmp_path / '中文.xtc'
    path.write_bytes(b'unchanged')
    alias = path
    with pytest.raises(RuntimeError):
        with native_reader_paths(path) as (alias,):
            assert alias.read_bytes() == b'unchanged'
            if os.name == 'nt':
                assert str(alias).isascii() and alias != path
            raise RuntimeError('cancel')
    assert path.read_bytes() == b'unchanged'
    if os.name == 'nt':
        assert not alias.exists()


def test_standalone_surface_without_basins(tmp_path, monkeypatch):
    from analysis import standalone as sa
    from test_standalone_analysis_v055 import _FakeRunner, _synthetic_gro, _fake_trusted_report
    tpr, xtc, gro = [tmp_path / name for name in ('md.tpr', 'md.xtc', 'md.gro')]
    tpr.write_bytes(b'x'); xtc.write_bytes(b'x'); gro.write_text(_synthetic_gro())
    seen = []
    def surface(source, base, temperature):
        seen.append(source)
        output = base.with_suffix('.png'); output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b'png')
        return [output]
    monkeypatch.setattr(sa, 'free_energy_landscape', surface)
    monkeypatch.setattr(sa, 'plot_xvg', lambda *args: [])
    monkeypatch.setattr(sa, 'plot_pca_projection', lambda *args: [])
    monkeypatch.setattr(sa, 'generate_scientific_report', _fake_trusted_report)
    result = sa.run_standalone_analysis(sa.discover_inputs([tpr, xtc, gro]), tmp_path / 'out',
        ['pca', 'free_energy_landscape'], runner=_FakeRunner(), max_analysis_frames=0)
    assert seen and any('pc1_pc2_fes.png' in p for p in result['plots'])
    assert not result['free_energy_basins']


def test_capability_probe_detects_named_distance_output(tmp_path):
    from types import SimpleNamespace
    from analysis.capabilities import probe_analysis_features
    class Runner:
        def run(self, command, **kwargs):
            text = 'GROMACS version: 2025.1' if '--version' in command else '-sf -oall -oav'
            return SimpleNamespace(returncode=0, stdout=text, stderr='')
    result = probe_analysis_features('gmx', Runner(), tmp_path / 'capabilities.json')
    assert result['features']['distance_average_output'] is True


def test_basin_report_does_not_print_none_ps(tmp_path):
    from analysis.scientific_report import generate_scientific_report
    result = generate_scientific_report(tmp_path, {}, ['free_energy_basins'], {}, [], basins={
        'basins': [{'rank': 1, 'delta_g_kj_mol': 0, 'population': 1,
                    'representative_frame': 3, 'representative_time_ps': None}]})
    text = Path(result['markdown']).read_text(encoding='utf-8')
    assert 'None ps' not in text
    assert '源文件未提供时间列' in text
