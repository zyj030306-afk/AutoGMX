"""Markdown/HTML report generation from recorded evidence."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Mapping

from . import __version__
from .config import (
    has_multicomponent_solution_schema,
    salt_definition,
    solution_definition,
    solution_recipe_definition,
)
from .solvent_selection import buffer_preset
from .errors import ValidationError
from analysis.artifact_manifest import atomic_write_bytes, atomic_write_json
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from analysis.result_model import AnalysisStatus, thaw_json
from analysis.result_registry import FrozenAnalysisResultRegistry

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]


def _simple_markdown_html(markdown: str) -> str:
    """Render the report without requiring a system Markdown executable."""
    try:
        import markdown as markdown_package
        body = markdown_package.markdown(markdown, extensions=["tables", "fenced_code"])
    except ImportError:
        body = "<pre>" + html.escape(markdown) + "</pre>"
    return (
        "<!doctype html><html><head><meta charset='utf-8'><title>AutoGMX report</title>"
        "<style>body{font:16px/1.55 system-ui;max-width:1050px;margin:2rem auto;padding:0 1rem}"
        "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:.35rem .6rem}"
        "code{background:#f2f4f5;padding:.1rem .25rem}img{max-width:100%}</style></head><body>"
        + body + "</body></html>"
    )


def _canonical_solution_report_values(config: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Adapt the immutable recipe to the small legacy-shaped report fields.

    Reports are a presentation boundary; they must not collapse a canonical
    multi-component recipe by calling ``solution_definition``/``salt_definition``.
    Keep every requested component visible while retaining the existing report
    template's two display slots.
    """
    recipe = solution_recipe_definition(config)
    cosolvents = [
        {
            "component": request.species,
            "category": "organic-solvent",
            "amount": request.target.value,
            "unit": request.target.unit,
            "incorporation": "automatic-reviewed",
            "neutralize": recipe.ions.neutralize,
            "forcefield_family": "catalog/reviewed",
        }
        for request in recipe.solvents.cosolvents
        if request.target.value > 0
    ]
    salts = [
        {
            "component": request.salt,
            "amount_mM": request.target.value if request.target is not None else 0,
            "enabled": request.target is not None and request.target.value > 0,
            "neutralize": recipe.ions.neutralize,
        }
        for request in recipe.salts
        if request.target is not None and request.target.value > 0
    ]
    direct = [
        {
            "component": request.species,
            "category": "ion",
            "amount": request.target.value,
            "unit": request.target.unit,
            "incorporation": "automatic-reviewed",
            "neutralize": recipe.ions.neutralize,
            "forcefield_family": "catalog/reviewed",
        }
        for request in recipe.ions.direct
        if request.target.value > 0
    ]
    additional = cosolvents + direct
    if additional:
        solution = {
            **additional[0],
            "component": ", ".join(str(item["component"]) for item in additional),
            "amount": ", ".join(f'{item["amount"]} {item["unit"]}' for item in additional),
            "components": additional,
        }
    else:
        solution = {
            "component": "",
            "category": "none",
            "amount": 0,
            "unit": "",
            "incorporation": "none",
            "neutralize": recipe.ions.neutralize,
            "forcefield_family": "catalog/reviewed",
            "components": [],
        }
    if salts:
        bulk = {
            "component": ", ".join(str(item["component"]) for item in salts),
            "amount_mM": ", ".join(str(item["amount_mM"]) for item in salts),
            "enabled": True,
            "neutralize": recipe.ions.neutralize,
            "components": salts,
        }
    else:
        bulk = {
            "component": None,
            "amount_mM": 0,
            "enabled": False,
            "neutralize": recipe.ions.neutralize,
            "components": [],
        }
    return solution, bulk


def generate_report(
    project_root: Path, config: Mapping[str, Any], *,
    result_snapshot: FrozenAnalysisResultRegistry | None = None,
) -> tuple[Path, Path]:
    """Render scientific values only from one immutable result snapshot."""
    reports = project_root / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    env_path = project_root / "config" / "environment.yaml"
    if env_path.is_file() and yaml is not None:
        environment = yaml.safe_load(env_path.read_text(encoding="utf-8")) or {}
    elif env_path.is_file():
        try:
            environment = json.loads(env_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            environment = {}
    else:
        environment = {}
    metadata_path = project_root / "config" / "project_metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.is_file() else {}
    analysis_path = project_root / "analysis" / "analysis_summary.json"
    analysis = json.loads(analysis_path.read_text(encoding="utf-8")) if analysis_path.is_file() else {}
    benchmark_path = reports / "gromacs_benchmark.json"
    benchmark = json.loads(benchmark_path.read_text(encoding="utf-8")) if benchmark_path.is_file() else {}
    sim = config.get("simulation", {})
    environment_cfg = config.get("environment", {})
    if has_multicomponent_solution_schema(config):
        solution, bulk_salt = _canonical_solution_report_values(config)
    else:
        solution = solution_definition(config)
        bulk_salt = salt_definition(config)
    bulk_salt_text = (
        "无体相盐（0 mM）"
        if not bulk_salt.get("enabled", bool(bulk_salt.get("amount_mM", 0)))
        else f"{bulk_salt['component']} at {bulk_salt['amount_mM']} mM"
    )
    if solution.get("components"):
        additional_solution_text = "; ".join(
            f"{item['component']} ({item['category']}) at {item['amount']} {item['unit']}"
            for item in solution["components"]
        )
    else:
        additional_solution_text = "none (0)"
    buffer_cfg = environment_cfg.get("buffer", {})
    buffer_cfg = buffer_cfg if isinstance(buffer_cfg, Mapping) else {}
    buffer_metadata = buffer_preset(str(buffer_cfg.get("name") or "none"))
    ff = config.get("forcefield", {})
    replicas = max(1, int(sim.get("replicas", 1)))
    representative_analysis = (
        project_root / "analysis" / "replica_001"
        if replicas > 1 else project_root / "analysis"
    )
    if result_snapshot is None:
        representative_analysis.mkdir(parents=True, exist_ok=True)
        loaded = load_snapshot_or_legacy(representative_analysis)
        if loaded.snapshot is None:
            raise ValidationError(f"Invalid analysis trust publication: {loaded.failure}")
        result_snapshot = loaded.snapshot
    labels = {
        "rmsd::receptor_backbone": "Receptor backbone RMSD",
        "rmsd::ligand_after_protein_fit": "Ligand RMSD after protein fit",
        "gyration::receptor": "Receptor radius of gyration",
        "hbond_count::receptor-ligand": "Receptor–ligand H-bonds",
        "distance_com::receptor-ligand": "Protein–ligand COM distance",
    }
    lines = [
        "# Molecular Dynamics Simulation Report", "",
        "> AutoGMX renders recorded statuses and frozen results; unverified scientific interpretation is suppressed.", "",
        f"- Run ID: `{result_snapshot.run_id}`",
        f"- Execution ID: `{result_snapshot.execution_id}`",
        f"- Result-set digest: `{result_snapshot.result_set_digest}`",
        f"- Representative run: `{'replica_001' if replicas > 1 else 'single run'}`; overlapping fields use this run only.",
        *(["> LEGACY_UNVERIFIED: rerun analysis before scientific interpretation."]
          if result_snapshot.run_id is None else []), "",
        "## System Information", "",
        f"- Workflow version: {__version__}",
        f"- GROMACS: {environment.get('gromacs_version', 'not recorded')}",
        f"- GROMACS executable: `{environment.get('gromacs_executable', 'not recorded')}`",
        f"- Python: {environment.get('python', 'not recorded')}",
        f"- Platform: {environment.get('platform', 'not recorded')}",
        "", "## Input Structure", "",
        f"- Input: `{config.get('project', {}).get('input_structure')}`",
    ]
    for component in metadata.get("selected_components", []):
        lines.append(
            f"- {component.get('id')} [{component.get('role', 'component')}]: {component.get('label')} "
            f"({component.get('kind')}, {component.get('atom_count')} atoms); "
            f"separated file=`{component.get('structure_file')}`; "
            f"net charge={component.get('net_charge_e', 'not recorded')} e "
            f"({component.get('charge_source', 'not recorded')})"
        )
    system = metadata.get("system", {})
    ion_categories = system.get("ion_categories", {})
    if not isinstance(ion_categories, Mapping):
        ion_categories = {}
    bulk_category = ion_categories.get("bulk_salt", {})
    molecular_category = ion_categories.get("molecular_counterions", {})
    neutralization_category = ion_categories.get("neutralization", {})
    if not isinstance(bulk_category, Mapping):
        bulk_category = {}
    if not isinstance(molecular_category, Mapping):
        molecular_category = {}
    if not isinstance(neutralization_category, Mapping):
        neutralization_category = {}
    lines.extend([
        f"- Total atoms after solvation: {system.get('total_atoms', 'not recorded')}",
        f"- Water molecules: {system.get('water_molecules', 'not recorded')}",
        f"- Ions: {system.get('ion_counts', 'not recorded')}",
        f"- Bulk-salt ions: {bulk_category.get('component') or 'none'}; "
        f"target={bulk_category.get('target_mM', 0)} mM; "
        f"pairs={bulk_category.get('target_pairs', 0)}",
        f"- Molecular-ion counterions: {molecular_category.get('species') or 'none'}; "
        f"count={molecular_category.get('count', 0)}",
        f"- Neutralization ions added: cation={neutralization_category.get('cation_added', 0)}, "
        f"anion={neutralization_category.get('anion_added', 0)}",
        f"- Box volume: {system.get('volume_nm3', 'not recorded')} nm³", "",
        "## Simulation Conditions", "",
        f"- System type: {environment_cfg.get('system_type', 'not recorded')}",
        f"- Target pH: {environment_cfg.get('ph')} (fixed protonation states; **not constant-pH MD**)",
        f"- Experimental buffer: {buffer_metadata['label']} "
        f"(`{buffer_metadata['id']}`) at {buffer_cfg.get('concentration_mM', 0)} mM; "
        f"explicit={buffer_cfg.get('explicit', False)}; pKa={buffer_metadata['pka']}; "
        f"recommended pH ranges={buffer_metadata['recommended_pH_ranges']}",
        f"- Bulk salt: {bulk_salt_text}; "
        f"neutralize={bulk_salt['neutralize']}",
        f"- Additional solution component: {additional_solution_text}; incorporation={solution['incorporation']}; "
        f"neutralize={solution['neutralize']}; "
        f"declared parameter family={solution.get('forcefield_family', 'built-in ions')}",
        f"- Force field / ligand route / water: {ff.get('protein')} / {ff.get('ligand')} / {ff.get('water')}",
        f"- Box type / solute distance: {config.get('box', {}).get('type')} / "
        f"{config.get('box', {}).get('distance_nm')} nm; selection={config.get('box', {}).get('selection_mode', 'manual')}",
        f"- Temperature / pressure: {sim.get('temperature_K')} K / {sim.get('pressure_bar')} bar",
        f"- Time step: {sim.get('timestep_fs')} fs",
        f"- Hydrogen mass repartition factor: {sim.get('mass_repartition_factor', 1)}",
        f"- Position restraints (NVT/NPT / production): {sim.get('position_restraints', True)} / "
        f"{sim.get('production_position_restraints', False)}",
        f"- NVT / NPT / production: {sim.get('nvt_time_ps')} (numeric: ps) / {sim.get('npt_time_ps')} (numeric: ps) / {sim.get('production_time_ns')} (numeric: ns)",
        f"- Replicas: {sim.get('replicas')}", "",
        "## GROMACS Performance Selection", "",
    ])
    benchmark_best = benchmark.get("best") if isinstance(benchmark, Mapping) else None
    if isinstance(benchmark_best, Mapping):
        lines.extend([
            f"- Fastest measured throughput: {benchmark_best.get('ns_per_day')} ns/day "
            f"({benchmark_best.get('hour_per_ns')} hour/ns)",
            f"- MPI ranks / OpenMP threads: {benchmark_best.get('mpi_ranks')} / "
            f"{benchmark_best.get('openmp_threads')}",
            f"- GPU policy / device: {benchmark_best.get('gpu_policy_label')} / "
            f"{benchmark_best.get('gpu_id')}",
            f"- Short-run estimate for the selected production length: "
            f"{benchmark_best.get('estimated_production_hours', 'not recorded')} hours",
            "- Full ranked parameters: [gromacs_benchmark.md](gromacs_benchmark.md) and "
            "[gromacs_benchmark.csv](gromacs_benchmark.csv)", "",
        ])
    else:
        lines.extend(["- Performance benchmark not run or no successful result was recorded.", ""])
    lines.extend([
        "## Quality Control", "",
        "See [quality_control.md](quality_control.md), [structure_validation.md](structure_validation.md) "
        "and [solvent_selection_report.md](solvent_selection_report.md). Final molecule counts are in "
        "[system_composition.csv](system_composition.csv). The pre-run decisions are recorded in "
        "[md_execution_plan.md](md_execution_plan.md) and [box_comparison.md](box_comparison.md). "
        "Structural-water decisions are in [structural_water_audit.md](structural_water_audit.md); "
        "ion counts and NPT-volume-corrected salt are in "
        "[effective_salt_concentration.md](effective_salt_concentration.md). "
        "NPT window diagnostics and effective sample sizes are in "
        "[equilibration_report.html](equilibration_report.html), "
        "[equilibration_windows.csv](equilibration_windows.csv) and "
        "[effective_sample_size.csv](effective_sample_size.csv).", "",
        "## Structural Stability and Interactions", "",
    ])
    organic = system.get("organic_cosolvent")
    if isinstance(organic, Mapping):
        achieved = organic.get("achieved_final", {})
        def achieved_text(key: str) -> str:
            try:
                return f"{float(achieved[key]):.4g}"
            except (KeyError, TypeError, ValueError):
                return "not recorded"
        lines.insert(
            lines.index("## Simulation Conditions") - 1,
            "- Organic co-solvent actually present: "
            f"{organic.get('cosolvent_molecules')} molecules; final composition "
            f"{achieved_text('% v/v')}% v/v, "
            f"{achieved_text('% w/w')}% w/w, "
            f"{achieved_text('mol%')} mol%",
        )
        accuracy = organic.get("accuracy_final", {})
        if isinstance(accuracy, Mapping) and accuracy.get("warning"):
            lines.insert(
                lines.index("## Structural Stability and Interactions") - 1,
                f"- Mixed-solvent packing warning: {accuracy['warning']}",
            )
    molecular_ion = system.get("molecular_ion")
    if isinstance(molecular_ion, Mapping):
        try:
            achieved_mM = f"{float(molecular_ion.get('achieved_mM')):.4g}"
        except (TypeError, ValueError):
            achieved_mM = "not recorded"
        lines.insert(
            lines.index("## Simulation Conditions") - 1,
            "- Molecular ion actually present: "
            f"{molecular_ion.get('molecule_count')} molecules "
            f"({achieved_mM} mM); counterion={molecular_ion.get('counterion')} "
            f"× {molecular_ion.get('counterions_per_molecule')} per molecule",
        )
    phosphate = system.get("phosphate_buffer")
    if isinstance(phosphate, Mapping):
        phosphate_requested = phosphate.get("requested", {})
        phosphate_method = (
            phosphate_requested.get("parameterization", "unknown")
            if isinstance(phosphate_requested, Mapping) else "unknown"
        )
        try:
            phosphate_mM = f"{float(phosphate.get('achieved_total_mM')):.4g}"
        except (TypeError, ValueError):
            phosphate_mM = "not recorded"
        lines.insert(
            lines.index("## Simulation Conditions") - 1,
            "- Potassium phosphate buffer actually present: "
            f"KH2PO4={phosphate.get('KH2PO4_count')} molecules; "
            f"K2HPO4={phosphate.get('K2HPO4_count')} molecules; "
            f"stoichiometric K+={phosphate.get('stoichiometric_K_count')}; "
            f"total phosphate={phosphate_mM} mM; parameters={phosphate_method}",
        )
    explicit_buffer = system.get("explicit_buffer")
    if isinstance(explicit_buffer, Mapping):
        buffer_requested = explicit_buffer.get("requested", {})
        buffer_method = (
            buffer_requested.get("parameterization", "unknown")
            if isinstance(buffer_requested, Mapping) else "unknown"
        )
        try:
            buffer_mM = f"{float(explicit_buffer.get('achieved_total_mM')):.4g}"
        except (TypeError, ValueError):
            buffer_mM = "not recorded"
        form_text = "; ".join(
            f"{item.get('label')}={item.get('count')}"
            for item in explicit_buffer.get("forms", [])
            if isinstance(item, Mapping)
        )
        lines.insert(
            lines.index("## Simulation Conditions") - 1,
            "- Explicit experimental buffer actually present: "
            f"{form_text}; counterion={explicit_buffer.get('stoichiometric_counterion')} "
            f"× {explicit_buffer.get('stoichiometric_counterion_count')}; "
            f"total buffer={buffer_mM} mM; parameters={buffer_method}",
        )
    rendered = []
    keys = list(labels) + [result.key for result in result_snapshot.results if result.key not in labels]
    for key in keys:
        result = result_snapshot.get(key)
        label = labels.get(key, key)
        if result is None:
            lines.append(f"- {label}: not recorded in the frozen snapshot")
            continue
        usable = result.allows_scientific_interpretation
        stats = thaw_json(result.statistics) if usable else {}
        evidence = ', '.join(f'{name}={value}' for name, value in stats.items())
        reason = result.failure.message if result.failure else result.details.get('reason', '')
        lines.append(f"- {label} [{result.status.value}]: " +
                     (evidence or str(reason) or 'No numeric scientific interpretation.'))
        for warning in result.warnings:
            lines.append(f"  - {warning.code}: {warning.message}")
        rendered.append({
            'result_key': key, 'status': result.status.value, 'statistics': stats,
            'sampling': result.sampling.to_dict() if result.sampling else None,
            'warnings': [warning.to_dict() for warning in result.warnings],
            'artifact_ids': list(result.artifacts), 'scientific_interpretation': usable,
        })
    aggregate_metrics = analysis.get("aggregate_scalar_metrics", {})
    if isinstance(aggregate_metrics, Mapping) and aggregate_metrics:
        lines.extend([
            "", "### Across-replica statistics — LEGACY_UNVERIFIED compatibility", "",
            "Historical aggregates are displayed for compatibility only. Scientific interpretation "
            "is suppressed; these values are not part of the representative-run trust snapshot.", "",
        ])
        for name, item in aggregate_metrics.items():
            if not isinstance(item, Mapping):
                continue
            lines.append(
                f"- `{name}`: across-replica mean={float(item.get('mean', 0)):.6g}; "
                f"between-replica SD={float(item.get('sample_standard_deviation', 0)):.6g}; "
                f"range={float(item.get('minimum', 0)):.6g}–{float(item.get('maximum', 0)):.6g}."
            )
    ensemble_report_path = reports / "ensemble_analysis.md"
    if ensemble_report_path.is_file():
        lines.extend([
            "", "### Equal-weight joint replica analysis", "",
            "- [Open the complete ensemble report](ensemble_analysis.md).",
            "- It contains the three unaveraged RMSD/RMSF curves, common PCA/cluster/FEL, "
            "replica-first DCCM/contact/DSSP aggregation and the VMD frame-to-replica map.",
            "- The combined viewer trajectory is not continuous dynamics at replica boundaries.",
        ])
    scientific_report = analysis.get("scientific_report") or {}
    if isinstance(scientific_report, Mapping) and scientific_report.get("html"):
        lines.extend([
            "",
            "### Publication-style figure report",
            "",
            "- A separate evidence-based report was generated with PNG/SVG/PDF figures, "
            "per-figure statistics, Chinese scientific interpretation and explicit limitations.",
            "- Open [MD_analysis_report.html](../analysis/report/MD_analysis_report.html) "
            "or [MD_analysis_report.md](../analysis/report/MD_analysis_report.md).",
        ])
    replica_summaries: list[dict[str, Any]] = []
    for raw in analysis.get("replica_summaries", []) if isinstance(analysis, Mapping) else []:
        path = Path(str(raw))
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(item, dict):
            replica_summaries.append(item)
    if replica_summaries:
        lines.extend(["", "### Per-replica publication-style reports", ""])
        for item in replica_summaries:
            replica_number = int(item.get("replica_analyzed", 0) or 0)
            report_item = item.get("scientific_report", {})
            report_html = report_item.get("html") if isinstance(report_item, Mapping) else None
            if report_html:
                try:
                    relative = Path(str(report_html)).relative_to(project_root)
                    link = "../" + relative.as_posix()
                except ValueError:
                    link = str(report_html)
                lines.append(f"- Replica {replica_number}: [{Path(str(report_html)).name}]({link})")
    warnings = analysis.get("standard", {}).get("warnings", []) + analysis.get("plot_warnings", [])
    for item in replica_summaries:
        warnings.extend(item.get("standard", {}).get("warnings", []))
        warnings.extend(item.get("plot_warnings", []))
    if warnings:
        lines.extend(["", "### Incomplete optional analyses", ""])
        lines.extend(f"- {warning}" for warning in warnings)
    # Gaussian preparation is checkpointed separately from trajectory results.
    if config.get("qm", {}).get("engine") == "gaussian":
        from .gaussian_substrate import read_verified_gaussian_preparation
        prepared = read_verified_gaussian_preparation(project_root, config)
        if prepared:
            conditions = prepared["conditions"]
            job_record = Path(prepared["input"]).parent.parent / "qm_summary.json"
            relative = job_record.relative_to(project_root.resolve()).as_posix()
            status = "Input exported" if prepared["status"] == "exported" else "Geometry optimization converged"
            lines.extend([
                "", "## Gaussian Substrate Preparation", "",
                f"- {status} using {conditions['method']}/{conditions['basis']}.",
                f"- Charge {prepared['charge']}, multiplicity {prepared['multiplicity']}.",
                f"- [Verified job record](../{relative})",
            ])
    lines.extend([
        "", "## Conclusions", "",
        "Any apparent stability applies only to the sampled time scale, starting pose, fixed protonation states and chosen force field. "
        "An RMSD plateau alone does not establish strong binding, biological function or an absolute binding free energy.", "",
        "## Required Limitations", "",
        "- A docking pose is not necessarily a native binding structure.",
        "- Results depend on initial coordinates, protonation, parameterization and sampling duration.",
        "- Non-water molecules may use imported reviewed parameters or automatically generated GAFF2/AM1-BCC candidates. Generated parameters are validated for file consistency and charge, but are not experimental validation; inorganic and highly charged buffer forms need particular scrutiny.",
        "- MM/PBSA and MM/GBSA are approximate endpoint methods; FEP/TI requires purpose-built alchemical states and is not automated here.",
        "- Covalent ligands, metal centers, heme, iron–sulfur clusters and complex cofactors require manual parameterization.",
        "- Membrane proteins require a membrane-building workflow and are outside this aqueous-box workflow.",
        "- One short simulation cannot prove biological activity.",
    ])
    markdown = reports / "final_report.md"
    markdown_text = "\n".join(lines) + "\n"
    atomic_write_bytes(markdown, markdown_text.encode("utf-8"))
    html_path = reports / "final_report.html"
    atomic_write_bytes(html_path, _simple_markdown_html(markdown_text).encode("utf-8"))
    atomic_write_json(reports / 'final_report_trace.json', {
        'schema_version': 1, 'renderer_id': 'final_report',
        'run_id': result_snapshot.run_id, 'execution_id': result_snapshot.execution_id,
        'result_set_digest': result_snapshot.result_set_digest, 'rendered_results': rendered,
    })
    return markdown, html_path
