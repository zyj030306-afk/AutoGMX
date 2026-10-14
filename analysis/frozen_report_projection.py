"""Project frozen scientific results into cautious Chinese figure text.

Only the result's canonical statistics supply numerical observations.  Figure
metadata may describe the selection and units, but cached prose is never used.
"""

from __future__ import annotations

from collections.abc import Mapping
import posixpath
import re
from typing import Any

from .metadata_references import resolve_result_details
from .result_model import AnalysisResult, AnalysisStatus, thaw_json


_TITLES = {
    'rmsd': '结构 RMSD', 'rmsf': '残基或原子 RMSF', 'gyration': '回转半径 Rg',
    'sasa': '溶剂可及表面积 SASA', 'hbond': '氢键', 'hbond_count': '氢键计数',
    'distance': '对象间距离', 'distance_com': '质心距离', 'contacts': '接触',
    'pca': '主成分分析', 'pca_eigenvalues': 'PCA 特征值',
    'free_energy_landscape': '相对自由能景观', 'temperature': '温度',
    'pressure': '压力', 'density': '密度', 'clustering': '构象聚类',
}

_MEANINGS = {
    'rmsd': 'RMSD 描述所选原子相对参考构象的偏移；仅凭均值不能判断收敛或活性。',
    'protein_rmsd': '蛋白 RMSD 描述相对参考构象的整体偏移；平台须由有效时间诊断支持。',
    'ligand_rmsd': '配体 RMSD 描述当前拟合方式下相对参考姿势的偏移；不能单独证明解离。',
    'rmsf': 'RMSF 描述当前选择和采样下各位置的波动，不等于独立重复间变异。',
    'gyration': '回转半径描述所选对象的紧凑程度，单个数值不能证明稳定性。',
    'sasa': 'SASA 描述所选表面对溶剂的可及程度，不能单独确定作用机制。',
    'hbond': '氢键计数取决于记录的几何定义；总体均值不等于逐键占有率。',
    'hbond_count': '氢键计数取决于记录的几何定义；总体均值不等于逐键占有率。',
    'distance': '距离反映所选对象的几何接近程度，不能单独证明结合或反应。',
    'distance_com': '质心距离反映对象整体接近程度，不能替代特定原子间距离。',
    'contacts': '接触值描述所设阈值下的几何邻近，不是相互作用能。',
    'temperature': '温度统计可辅助检查当前采样区间的热浴行为。',
    'pressure': '瞬时压力可大幅波动，长期解释须结合体积与系综设置。',
    'density': '密度变化可辅助评估盒体积松弛，须结合温压与体系组成。',
    'pca': 'PCA 描述所选坐标基底中的构象覆盖，不单独证明收敛。',
    'pca_eigenvalues': '特征值描述坐标方差分布，不单独证明功能运动。',
    'free_energy_landscape': '该结果仅描述当前采样得到的相对概率景观。',
}

_RELATED = {
    'rmsd': '结合 RMSF、Rg、PCA 与独立重复检查。',
    'protein_rmsd': '结合 RMSF、Rg、PCA 与独立重复检查。',
    'ligand_rmsd': '结合配体距离、接触、氢键与独立重复检查。',
    'sasa': '结合 Rg、接触和代表结构检查。',
    'hbond': '结合距离、角度分布和逐键占有率检查。',
    'hbond_count': '结合距离、角度分布和逐键占有率检查。',
}


def _source_key(value: str) -> str:
    return posixpath.normpath(str(value).replace('\\', '/'))


def _source_item(items: Mapping[str, Any], source: str | None) -> tuple[str | None, Any]:
    if source is None:
        return next(iter(items.items())) if len(items) == 1 else (None, None)
    normalized = _source_key(source)
    matches = [(key, item) for key, item in items.items()
               if _source_key(key) == normalized]
    return matches[0] if len(matches) == 1 else (None, None)


def _number(value: Any) -> str:
    return f'{value:.4g}' if type(value) in (float, int) else str(value)


def _basis(stats: Mapping[str, Any], metadata: Mapping[str, Any]) -> str:
    semantics = str(stats.get('temporal_semantics') or '').upper()
    if semantics == 'NON_TEMPORAL':
        hinted = metadata.get('statistical_basis')
        return str(hinted) if hinted in {
            'non_temporal', 'residue_or_atom_positions', 'eigenmodes', 'clusters',
            'sampled_conformations', 'sampled_probability_surface', 'matrix_cells',
            'histogram_bins',
        } else 'non_temporal'
    if semantics == 'SNAPSHOT':
        return 'snapshot'
    if semantics == 'TIME_SERIES':
        # A declared time series with exactly one observed point has no time
        # variation to analyse; it stays under the snapshot guard and never
        # reports SD/CI/ESS/ACF, drift, or convergence.
        if stats.get('n_points') == 1 or stats.get('n_frames') == 1:
            return 'snapshot'
        return 'time_series'
    # Absent or unknown temporal semantics must not infer an MD frame from a
    # single point; a conservative frozen_result keeps temporal statistics out.
    return 'frozen_result'


def _histogram_ordinate_unit(metadata: Mapping[str, Any]) -> str:
    figure = metadata.get('figure_metadata', {})
    units = figure.get('units', {})
    label = str(figure.get('y_label') or '').strip().lower()
    ordinate = str(units.get('y') or '').strip() if isinstance(units, Mapping) else ''
    return ordinate if (ordinate and label not in {'', '未记录', 'unrecorded', 'unknown', 'not recorded'}
                        and (label == ordinate.lower() or ordinate.lower() in label)) else ''


def _observation(stats: Mapping[str, Any], basis: str, metadata: Mapping[str, Any]) -> str:
    if not stats:
        return '冻结结果未记录可解释的数值统计。'
    units = metadata.get('figure_metadata', {}).get('units', {})
    unit = f" {units.get('y')}" if isinstance(units, Mapping) and units.get('y') else ''
    parts = []
    if basis == 'histogram_bins':
        # Canonical statistics aggregate y/bin heights, not x coordinates.
        # A historical copied x unit without an ordinate label is ambiguous.
        ordinate = _histogram_ordinate_unit(metadata)
        unit = f' {ordinate}' if ordinate else ''
        parts.append('冻结描述统计针对纵轴箱高度（Y），不代表横轴分布的加权物理均值。')
        if not ordinate:
            parts.append('纵轴单位未记录或含义不明确；箱高度统计省略单位。')
    if basis == 'snapshot':
        value = stats.get('value', stats.get('mean'))
        if value is not None:
            parts.append(f'单帧数值为 {_number(value)}{unit}。')
        parts.append('仅一个采样点，不评估波动、漂移或收敛。')
    else:
        for key, label in (('mean', '均值'), ('median', '中位数'), ('std', '标准差'),
                           ('min', '最小值'), ('max', '最大值')):
            if key in stats and (key != 'std' or stats.get('n_points', stats.get('n_frames', 2)) != 1):
                quantity = '箱高度' if basis == 'histogram_bins' else ''
                parts.append(f'{quantity}{label}为 {_number(stats[key])}{unit}。')
        if 'value' in stats and not parts:
            parts.append(f"记录值为 {_number(stats['value'])}{unit}。")
        count = stats.get('n_points', stats.get('n_frames'))
        if count is not None:
            parts.append(f'记录点数为 {_number(count)}。')
        if basis == 'time_series':
            for key, label in (('ci95_low', '95% CI 下限'), ('ci95_high', '95% CI 上限'),
                               ('effective_samples', '有效样本数估计')):
                if key in stats:
                    parts.append(f'{label}为 {_number(stats[key])}。')
        elif basis != 'frozen_result':
            parts.append('横轴不是时间；这些位置或采样点不能当作独立时间帧。')
    return ''.join(parts) or '冻结结果未记录可解释的一维数值统计。'


def _diagnostic_text(value: Any, basis: str) -> str:
    """Select safe report prose; the complete original remains frozen evidence."""
    text = str(value or '')
    if basis == 'time_series':
        return text
    temporal = r'\b(?:ESS|ACF|CI|autocorrel\w*|effective[\s_-]+sampl\w*|time[\s_-]*(?:interval|window|range))\b|有效样本|自相关|时间区间|时间窗口|置信区间|平台'
    single_point = r'\b(?:SD|std|standard[\s_-]+deviation|drift\w*|converg\w*)\b|标准差|漂移|收敛'
    if re.search(temporal, text, re.IGNORECASE) or (
        basis == 'snapshot' and re.search(single_point, text, re.IGNORECASE)
    ):
        return ''
    return text


def _sasa_validation_diagnostic(validation: Mapping[str, Any]) -> str:
    """Bounded diagnostic fields only; arbitrary frozen evidence stays in JSON."""
    records = [('主检查', validation)]
    records.extend((label, validation[field]) for field, label in (
        ('membership_validation', '成员检查'), ('geometry_validation', '几何检查'),
        ('component_whole_validation', '组件完整性检查')) if isinstance(validation.get(field), Mapping))
    parts = []
    for label, record in records:
        fields = []
        details = record.get('details')
        for values in (record, details if isinstance(details, Mapping) else {}):
            for key in ('status', 'code', 'frame_index', 'frame', 'frame_count', 'component_id',
                        'check', 'check_name', 'selection', 'output_group', 'missing_atoms'):
                value = values.get(key)
                if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                    fields.append(f'{key}={str(value)[:160]}')
                elif key == 'missing_atoms' and isinstance(value, (list, tuple)):
                    fields.append('missing_atoms=' + str(value[:12])[:160])
                    if len(value) > 12:
                        fields.append(f'另有 {len(value) - 12} 个原子，见完整冻结记录')
        if fields:
            parts.append(f'{label}：' + '，'.join(dict.fromkeys(fields)))
    return '；'.join(parts)[:1500]


def project_frozen_figure(result: AnalysisResult, *, source: str | None = None) -> dict[str, Any]:
    """Create one figure row from immutable result statistics and verified metadata."""
    if not isinstance(result, AnalysisResult):
        raise TypeError('result must be AnalysisResult')
    details = thaw_json(result.details)
    details = resolve_result_details(details)
    stats = thaw_json(result.statistics)
    source_stats = stats.get('by_source') if isinstance(stats.get('by_source'), Mapping) else None
    source_metadata = details.get('figure_analyses_by_source')
    source_metadata = source_metadata if isinstance(source_metadata, Mapping) else {}
    selected_source = None
    selected_stats: dict[str, Any] = {}
    selected_metadata: dict[str, Any] = {}
    if source_stats is not None:
        selected_source, source_value = _source_item(source_stats, source)
        if isinstance(source_value, Mapping):
            selected_stats = dict(source_value)
    elif (not source_metadata and source is None) or (
        len(source_metadata) == 1 and _source_item(source_metadata, source)[0] is not None
    ):
        selected_stats = dict(stats)
        selected_stats.pop('by_source', None)
    if source_metadata:
        metadata_source, source_value = _source_item(source_metadata, source or selected_source)
        if isinstance(source_value, Mapping) and (source_stats is None or
                selected_source is None or _source_key(metadata_source) == _source_key(selected_source)):
            selected_metadata = dict(source_value)
            selected_source = selected_source or metadata_source
    elif isinstance(details.get('figure_analysis'), Mapping) and (source_stats is None or selected_source is not None):
        selected_metadata = dict(details['figure_analysis'])
    # A multi-source result never borrows a different source's metadata.
    if source_stats is not None and not selected_stats:
        selected_metadata = {}
    figure_metadata = selected_metadata.get('figure_metadata')
    figure_metadata = dict(figure_metadata) if isinstance(figure_metadata, Mapping) else {}
    kind = str(selected_metadata.get('kind') or result.analysis_id)
    basis = _basis(selected_stats, selected_metadata)
    usable = result.allows_scientific_interpretation and bool(selected_stats)
    evidence_only = (result.allows_scientific_interpretation and not stats and
                     (source is None or selected_source is not None) and
                     (not source_metadata or bool(selected_metadata)))
    diagnostic = result.status is AnalysisStatus.SUSPECT and bool(selected_stats)
    warning_text = '; '.join(
        f'{item.code}: {_diagnostic_text(item.message, basis) or "冻结诊断信息需检查；原始证据保存在结果中。"}'
        for item in result.warnings
    )
    failure = result.failure
    validation = details.get('scientific_validation')
    validation = dict(validation) if isinstance(validation, Mapping) else {}
    reasons = [_diagnostic_text(failure.message, basis) if failure else '',
               _diagnostic_text(details.get('reason') or details.get('capability_reason'), basis)]
    if validation and not usable:
        reasons.append(_diagnostic_text(validation.get('message'), basis))
    if failure and failure.dependency_id:
        reasons.append(f'依赖：{failure.dependency_id}')
    if result.dependencies and not usable:
        reasons.append('依赖结果：' + ', '.join(result.dependencies))
    if source is not None and not selected_stats:
        reasons.append(f'冻结来源缺少独立统计或匹配失败：{source}')
    elif len(source_metadata) > 1 and source_stats is None and not selected_stats:
        reasons.append('多个冻结来源缺少逐来源统计；无法将整体统计分配到单图')
    reason = '；'.join(item for item in reasons if item)
    if evidence_only:
        reason = '未记录一维统计；仅展示冻结证据，不作一维数值解读。'
    if not reason and not usable:
        reason = ('旧版结果来源未验证。' if result.status is AnalysisStatus.LEGACY_UNVERIFIED
                  else f'{result.status.value}：没有可用的科学结果。')
    title = str(selected_metadata.get('title') or _TITLES.get(kind) or
                _TITLES.get(result.analysis_id) or f'{result.analysis_id} / {result.object_id}')
    caption = f'{title}；对象：{result.object_id}；状态：{result.status.value}。'
    if selected_source:
        caption += f' 冻结数值来源：{selected_source}。'
    analysis = (_observation(selected_stats, basis, selected_metadata) if usable else
                ('诊断统计仅供排查：' + _observation(selected_stats, basis, selected_metadata)
                 if diagnostic else f'{result.status.value}：{reason}'))
    if diagnostic:
        analysis += ' 不据此生成正常科学结论。'
    stability = None
    if usable and basis == 'time_series' and selected_metadata.get('stats') == selected_stats:
        candidate = selected_metadata.get('stability')
        if isinstance(candidate, Mapping) and candidate.get('status') in {
            'STABLE', 'DRIFT', 'UNSTABLE', 'INSUFFICIENT_DATA', 'NO_PLATEAU',
            '存在持续漂移',
        }:
            stability = {'status': candidate['status']}
            analysis += f" 冻结窗口诊断状态为 {candidate['status']}；该诊断不证明热力学收敛。"
            # Drift prose comes from the bound structured diagnostic, never the
            # cached figure narrative, and remains subject to the guards above.
            if candidate['status'] in {'DRIFT', '存在持续漂移'}:
                interpretation = candidate.get('interpretation')
                if isinstance(interpretation, str) and interpretation:
                    stability['interpretation'] = interpretation
                    analysis += f' 冻结漂移诊断限制：{interpretation}。'
    meaning = ((_MEANINGS.get(kind) or '这些数值仅描述当前选择与采样，不单独证明机制或收敛。') if usable else
               (reason if evidence_only else '科学解释已抑制。'))
    if usable and basis == 'histogram_bins':
        meaning = '这些描述值概括分布箱高度，不是距离或角度的加权平均，也不等于每个时间帧的事件数。'
    caution = ('单条轨迹不能代替独立重复。' if usable else reason)
    if warning_text:
        caution = f'{caution} {warning_text}'
    # These are frozen result-local diagnostic records, not observation stats.
    # Preserve nested sampling schemas without claiming time-axis ESS or CI.
    validation_details = validation.get('details')
    diagnostics = validation_details.get('diagnostics') if isinstance(validation_details, Mapping) else None
    assessment = diagnostics.get('PCAConfidenceAssessment') if isinstance(diagnostics, Mapping) else None
    if isinstance(assessment, Mapping):
        level = str(assessment.get('level') or '')
        raw_reasons = assessment.get('reasons') or ()
        diagnostic_reasons = [safe for item in raw_reasons
                              if (safe := _diagnostic_text(item, basis))]
        caution += f' PCA 冻结诊断等级：{level}。'
        if diagnostic_reasons:
            caution += '；'.join(diagnostic_reasons)
        if len(diagnostic_reasons) != len(raw_reasons):
            caution += ' 其余诊断仅保存在冻结证据中。'
        cosine = diagnostics.get('cosine_content')
        if isinstance(cosine, Mapping) and cosine.get('status') == 'CALCULATED':
            values = [f'{mode.upper()}={_number(cosine[mode])}' for mode in ('pc1', 'pc2')
                      if cosine.get(f'{mode}_status') == 'CALCULATED' and
                      type(cosine.get(mode)) in (int, float)]
            if values:
                caution += ' PCA 冻结 cosine content 诊断：' + '，'.join(values) + '；仅作采样诊断，不改变冻结置信等级。'
    return {
        'title': title, 'kind': kind, 'caption': caption,
        'stats': selected_stats if usable else {},
        'diagnostic_statistics': selected_stats if diagnostic else {},
        'statistical_basis': basis, 'figure_metadata': figure_metadata,
        'stability': stability, 'analysis': analysis, 'meaning': meaning,
        'related': _RELATED.get(kind, '结合相关指标、代表结构与独立重复检查。'),
        'caution': caution, 'reason': reason, 'warnings': warning_text,
        'source': selected_source,
        'scientific_validation': validation,
        'ordinate_unit': (_histogram_ordinate_unit(selected_metadata) if basis == 'histogram_bins'
                          else (figure_metadata.get('units') or {}).get('y', '')),
        'validation_diagnostic': (_sasa_validation_diagnostic(validation)
                                  if result.analysis_id.startswith('sasa') and validation else ''),
    }
