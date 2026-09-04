"""Standard GROMACS trajectory analyses."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from analysis.plotting import read_xvg
from workflow.runner import CommandRunner


def _numbered_group_names(
    groups: Mapping[str, int],
    prefix: str,
    *,
    suffix: str = "",
) -> list[tuple[int, str]]:
    """Return available component groups in numeric rather than lexical order."""

    pattern = re.compile(
        rf"{re.escape(prefix)}(?P<number>[1-9][0-9]*){re.escape(suffix)}"
    )
    matched: list[tuple[int, str]] = []
    for raw_name, group_number in groups.items():
        if group_number is None:
            continue
        name = str(raw_name)
        match = pattern.fullmatch(name)
        if match is not None:
            matched.append((int(match.group("number")), name))
    return sorted(matched, key=lambda item: (item[0], item[1].casefold()))


def legacy_ligand_group_names(
    groups: Mapping[str, int | None],
) -> list[str]:
    """Return traditional per-resname ligand groups, never component groups."""

    component = re.compile(r"Ligand_Component_[1-9][0-9]*")
    return [
        str(name) for name, number in groups.items()
        if number is not None
        and str(name).startswith("Ligand_")
        and component.fullmatch(str(name)) is None
    ]


def _run_optional(
    runner: CommandRunner,
    command: Sequence[str],
    *,
    cwd: Path,
    inputs: list[Path],
    outputs: list[Path],
    stdin: str | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[bool, str | None]:
    result = runner.run(
        command, cwd=cwd, stdin=stdin, required_inputs=inputs,
        expected_outputs=outputs, allow_failure=True, env=env,
    )
    if result.returncode != 0:
        return False, (result.stdout + "\n" + result.stderr)[-1000:].strip()
    absent = [str(path) for path in outputs if not path.is_file() or path.stat().st_size == 0]
    if absent:
        return False, "Missing optional output: " + ", ".join(absent)
    return True, None


def _selection_group(name: str) -> str:
    """Return a safely quoted GROMACS group name for selection expressions."""
    return '"' + str(name).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _hbond_not_applicable(error: str | None) -> bool:
    """Recognize donor/acceptor absence across GROMACS diagnostic variants."""
    if not error:
        return False
    text = " ".join(str(error).replace("\r", "").split())
    no_donor = re.search(
        r"\b(?:has\s+)?no\s+(?:detectable\s+)?(?:hydrogen[- ]bond\s+)?donors?\b",
        text,
        flags=re.IGNORECASE,
    )
    no_acceptor = re.search(
        r"\b(?:has\s+)?no\s+(?:detectable\s+)?(?:hydrogen[- ]bond\s+)?acceptors?\b",
        text,
        flags=re.IGNORECASE,
    )
    return bool(no_donor and no_acceptor)


def _concise_error(error: str | None) -> str:
    """Reduce a GROMACS diagnostic to one report-safe sentence.

    Complete stdout/stderr remains in ``commands.log``.  Analysis summaries
    should not duplicate a multi-page GROMACS banner or a failed fallback
    transcript, as happened in the v0.5.17 real-world report.
    """
    if not error:
        return "command failed without a diagnostic"
    text = str(error).replace("\r", "")
    if _hbond_not_applicable(text):
        return "selected group has no detectable hydrogen-bond donor or acceptor atoms"
    fatal = re.search(
        r"Fatal error:\s*(.+?)(?:\n\s*\n|\n-[-]+\n|$)",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if fatal:
        return " ".join(fatal.group(1).split())[:500]
    missing = re.search(r"Missing optional output:.+", text, flags=re.IGNORECASE)
    if missing:
        return " ".join(missing.group(0).split())[:500]
    useful = [
        line.strip()
        for line in text.splitlines()
        if line.strip()
        and not set(line.strip()) <= {"-"}
        and "For more information" not in line
        and "website at " not in line
    ]
    return " ".join((useful[-1:] or [text.strip()]))[:500]


def write_distance_selection_file(
    path: Path,
    receptor: str,
    ligand_groups: Sequence[str],
) -> Path:
    """Write one named COM-distance selection per ligand."""
    path.parent.mkdir(parents=True, exist_ok=True)
    receptor_group = _selection_group(receptor)
    lines = []
    for ligand in ligand_groups:
        selection_name = _selection_group(f"{receptor}-{ligand}")
        ligand_group = _selection_group(ligand)
        lines.append(
            f"{selection_name} com of group {receptor_group} "
            f"plus com of group {ligand_group};"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def split_batch_xvg(
    source: Path,
    ligand_groups: Sequence[str],
    targets: Sequence[Path],
) -> list[Path]:
    """Split a multi-series XVG using legends, never positional guessing."""
    if len(ligand_groups) != len(targets):
        raise ValueError("Ligand and target counts differ")
    data = read_xvg(source)
    columns = data["columns"]
    legends: Mapping[int, str] = data["legends"]
    if not legends:
        raise ValueError(f"Batch output has no series legends: {source}")
    used: set[int] = set()
    selected: list[tuple[str, int, Path]] = []
    for ligand, target in zip(ligand_groups, targets):
        token = ligand.casefold()
        matches = [
            index for index, legend in legends.items()
            if token in str(legend).casefold() and index + 1 < len(columns)
        ]
        if len(matches) != 1 or matches[0] in used:
            raise ValueError(
                f"Cannot uniquely map {ligand!r} to batch legends "
                f"{dict(legends)!r}"
            )
        used.add(matches[0])
        selected.append((ligand, matches[0], target))

    written: list[Path] = []
    for ligand, series_index, target in selected:
        target.parent.mkdir(parents=True, exist_ok=True)
        x_values = columns[0]
        y_values = columns[series_index + 1]
        rows = [
            f'@ title "{str(data["title"]).replace(chr(34), chr(39))}"',
            f'@ xaxis  label "{str(data["xlabel"]).replace(chr(34), chr(39))}"',
            f'@ yaxis  label "{str(data["ylabel"]).replace(chr(34), chr(39))}"',
            f'@ s0 legend "{ligand.replace(chr(34), chr(39))}"',
        ]
        rows.extend(f"{x:.12g} {y:.12g}" for x, y in zip(x_values, y_values))
        target.write_text("\n".join(rows) + "\n", encoding="utf-8")
        written.append(target)
    return written


def run_standard_analyses(
    gmx: str,
    tpr: Path,
    fitted_xtc: Path,
    edr: Path,
    index: Path,
    root: Path,
    groups: Mapping[str, int],
    options: Mapping[str, Any],
    runner: CommandRunner,
) -> dict[str, Any]:
    """Run enabled GROMACS analyses; optional-tool failures are recorded, never fabricated."""
    root.mkdir(parents=True, exist_ok=True)
    multimer_mode = options.get("multimer_mode", False)
    if type(multimer_mode) is not bool:
        raise ValueError("多聚体分析选项必须是布尔值。")
    if multimer_mode and groups.get("Multimer_Aggregate") is None:
        raise ValueError(
            "多聚体 RMSD/RMSF 需要 Multimer_Aggregate 索引组；"
            "不会回退到单体分析。"
        )
    protein_chain_groups = _numbered_group_names(groups, "Protein_Chain_")
    protein_chain_backbones = _numbered_group_names(
        groups, "Protein_Chain_", suffix="_Backbone"
    )
    ligand_component_groups = _numbered_group_names(
        groups, "Ligand_Component_"
    )
    start_ps = float(options.get("start_time_ns", 0) or 0) * 1000.0
    receptor = "Protein" if groups.get("Protein") is not None else "Nucleic"
    individual_ligands = legacy_ligand_group_names(groups)
    # The aggregate "Ligand" group duplicates every per-residue group.  When
    # individual groups exist, analyze only those groups so each trajectory is
    # scanned once per actual ligand rather than once more for the aggregate.
    ligand_groups = (
        individual_ligands
        if individual_ligands
        else (["Ligand"] if groups.get("Ligand") is not None else [])
    )
    available_threads = max(1, int(os.cpu_count() or 1))
    requested_threads = int(options.get("analysis_cpu_threads", 0) or 0)
    analysis_threads = (
        available_threads
        if requested_threads <= 0
        else max(1, min(available_threads, requested_threads))
    )
    analysis_env = {
        "OMP_NUM_THREADS": str(analysis_threads),
        "GMX_OPENMP_MAX_THREADS": str(analysis_threads),
    }

    def ligand_label(group: str) -> str:
        if group == "Ligand":
            return "ligand"
        return "ligand_" + re.sub(r"[^A-Za-z0-9_.-]+", "_", group.removeprefix("Ligand_")).strip("_").lower()

    energy_time_args = ["-b", f"{start_ps:g}"]
    if options.get("end_time_ns") is not None:
        energy_time_args.extend(["-e", f"{float(options['end_time_ns']) * 1000:g}"])
    trajectory_time_args = (
        [] if options.get("trajectory_preprocessed_time_range")
        else list(energy_time_args)
    )
    produced: list[Path] = []
    warnings: list[str] = []
    features = dict(options.get("gromacs_analysis_features") or {})
    pbc_disable_flags = {
        str(command): str(flag)
        for command, flag in dict(features.get("pbc_disable_flags") or {}).items()
        if flag
    }
    analysis_reference_raw = options.get("analysis_reference_structure")
    analysis_reference = (
        Path(str(analysis_reference_raw))
        if analysis_reference_raw and Path(str(analysis_reference_raw)).is_file()
        else tpr
    )
    heavy_trajectory_raw = options.get("heavy_analysis_trajectory")
    heavy_trajectory = (
        Path(str(heavy_trajectory_raw))
        if heavy_trajectory_raw and Path(str(heavy_trajectory_raw)).is_file()
        else fitted_xtc
    )
    capabilities_record_raw = options.get("gromacs_capabilities_record")
    capabilities_record = (
        Path(str(capabilities_record_raw))
        if capabilities_record_raw and Path(str(capabilities_record_raw)).is_file()
        else None
    )
    distance_mode = "not-requested"
    contact_mode = "not-requested"
    fallback_reasons: list[str] = []
    analysis_outcomes: list[dict[str, Any]] = []
    provenance: dict[str, dict[str, Any]] = {}
    coordinate_pbc_failure: str | None = None
    time_window_ns = {
        "start": float(options.get("start_time_ns", 0) or 0),
        "end": (
            None
            if options.get("end_time_ns") is None
            else float(options["end_time_ns"])
        ),
    }

    def molecular_object(
        group: str | None,
        role: str,
        *,
        name: str | None = None,
    ) -> dict[str, Any] | None:
        if group is None:
            return None
        return {
            "name": str(name or group),
            "role": role,
            "group": str(group),
            "group_index": groups.get(str(group)),
        }

    def make_provenance(
        analysis: str,
        *,
        object_a: dict[str, Any] | None,
        object_b: dict[str, Any] | None = None,
        measure_selection: str | Sequence[str] | None = None,
        fit_group: str | None = None,
        reference: str | None = None,
        metric: str,
        unit: str,
        parameters: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        selection: dict[str, Any] = {
            "object_a": None if object_a is None else object_a.get("group"),
            "object_b": None if object_b is None else object_b.get("group"),
            "measure": measure_selection,
            "fit": fit_group,
        }
        return {
            "analysis": analysis,
            "object_a": object_a,
            "object_b": object_b,
            "selection": selection,
            "fit": {
                "group": fit_group,
                "reference": reference,
            },
            "reference": reference,
            "time_window_ns": dict(time_window_ns),
            "metric": metric,
            "unit": unit,
            "parameters": dict(parameters or {}),
        }

    def record_outcome(
        analysis: str,
        target: str,
        status: str,
        *,
        output_paths: Sequence[Path] = (),
        details: Mapping[Path, Mapping[str, Any]] | None = None,
        common_provenance: Mapping[str, Any] | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        if status not in {
            "produced", "not-applicable", "failed", "upstream-missing",
        }:
            raise ValueError(f"Unsupported analysis outcome status: {status}")
        paths = [str(Path(path)) for path in output_paths]
        outcome: dict[str, Any] = {
            "id": f"{analysis}:{target}",
            "analysis": analysis,
            "target": target,
            "status": status,
            "outputs": paths,
        }
        if reason:
            outcome["reason"] = _concise_error(reason)
        if common_provenance:
            outcome["provenance"] = dict(common_provenance)
        analysis_outcomes.append(outcome)
        for raw_path in output_paths:
            path = Path(raw_path)
            item = (
                dict(details[path])
                if details is not None and path in details
                else dict(common_provenance or {})
            )
            item.update({
                "outcome_id": outcome["id"],
                "status": status,
                "output": str(path),
            })
            provenance[str(path)] = item
        return outcome

    def run_optional(
        command: Sequence[str],
        *,
        cwd: Path,
        inputs: list[Path],
        outputs: list[Path],
        stdin: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> tuple[bool, str | None]:
        """Run an analysis command with version-probed PBC protection.

        The input trajectory has already passed through whole/center, nojump
        and fitting.  Re-running GROMACS molecule reconstruction on that file
        caused the repeated ``mshift.cpp`` failures seen in the v0.5.17 field
        log.  Disable only the supported reconstruction option for the exact
        installed subcommand.  If a build still reports the same topology PBC
        failure, stop launching further coordinate analyses instead of
        repeating the expensive failure for every metric.
        """
        nonlocal coordinate_pbc_failure
        argv = [str(item) for item in command]
        coordinate_input = any(
            Path(item) in {fitted_xtc, heavy_trajectory}
            for item in inputs
        )
        if coordinate_input and coordinate_pbc_failure:
            return False, (
                "upstream coordinate analyses were stopped after a repeated "
                f"GROMACS PBC reconstruction failure: {coordinate_pbc_failure}"
            )
        if coordinate_input and len(argv) > 1:
            flag = pbc_disable_flags.get(argv[1])
            if flag and flag not in argv:
                argv.append(flag)
        ok, error = _run_optional(
            runner, argv, cwd=cwd, inputs=inputs, outputs=outputs,
            stdin=stdin, env=env,
        )
        if (
            coordinate_input
            and not ok
            and error
            and "inconsistent shifts over periodic boundaries" in error.casefold()
        ):
            coordinate_pbc_failure = _concise_error(error)
            warnings.append(
                "coordinate-analysis circuit breaker activated: "
                + coordinate_pbc_failure
            )
        return ok, error

    def run(
        name: str,
        command: list[str],
        output: Path,
        stdin: str | None = None,
        *,
        analysis: str,
        target: str,
        output_provenance: Mapping[str, Any],
    ) -> bool:
        output.parent.mkdir(parents=True, exist_ok=True)
        command_inputs = [index]
        for flag in ("-s", "-f"):
            if flag in command:
                command_inputs.append(Path(command[command.index(flag) + 1]))
        ok, error = run_optional(
            command + trajectory_time_args, cwd=output.parent,
            inputs=command_inputs, outputs=[output],
            stdin=stdin, env=analysis_env,
        )
        if ok:
            produced.append(output)
            record_outcome(
                analysis, target, "produced",
                output_paths=[output],
                common_provenance=output_provenance,
            )
        else:
            concise = _concise_error(error)
            warnings.append(f"{name}: {concise}")
            record_outcome(
                analysis, target, "failed",
                common_provenance=output_provenance,
                reason=concise,
            )
        return ok

    if options.get("rmsd", True):
        specs = [("receptor_backbone", "Backbone", "Backbone"), ("complex", "Backbone", "Complex")]
        if groups.get("C-alpha") is not None:
            specs.append(("protein_calpha", "C-alpha", "C-alpha"))
        for ligand_group in ligand_groups:
            specs.append((f"{ligand_label(ligand_group)}_after_protein_fit", "Backbone", ligand_group))
        if multimer_mode:
            specs.append(
                ("multimer/multimer", "Backbone", "Multimer_Aggregate")
            )
            specs.extend(
                (f"by_chain/chain_{position}", group, group)
                for position, group in protein_chain_backbones
            )
            specs.extend(
                (f"by_ligand/ligand_{position}", "Backbone", group)
                for position, group in ligand_component_groups
            )
        for label, fit, measure in specs:
            out = root / "rmsd" / f"{label}.xvg"
            role = (
                "multimer"
                if measure == "Multimer_Aggregate"
                else "protein-chain"
                if measure.startswith("Protein_Chain_")
                else "ligand"
                if measure.startswith("Ligand")
                else ("complex" if measure == "Complex" else "receptor")
            )
            run(
                label,
                [gmx, "rms", "-s", str(tpr), "-f", str(fitted_xtc),
                 "-n", str(index), "-o", str(out)],
                out,
                f"{groups[fit]}\n{groups[measure]}\n",
                analysis="rmsd",
                target=label,
                output_provenance=make_provenance(
                    "rmsd",
                    object_a=molecular_object(measure, role),
                    object_b=molecular_object(
                        measure, "reference-structure",
                        name=f"{measure} in TPR reference structure",
                    ),
                    measure_selection=measure,
                    fit_group=fit,
                    reference="reference coordinates embedded in the input TPR",
                    metric="least-squares-fitted root-mean-square displacement",
                    unit="nm",
                ),
            )
    if options.get("rmsf", True):
        rmsf_specs = [("receptor_residue", receptor, True, "receptor")]
        if groups.get("C-alpha") is not None:
            rmsf_specs.append(("calpha", "C-alpha", False, "receptor"))
        if multimer_mode:
            rmsf_specs.extend(
                (
                    f"by_chain/chain_{position}",
                    group,
                    True,
                    "protein-chain",
                )
                for position, group in protein_chain_groups
            )
            rmsf_specs.extend(
                (
                    f"by_ligand/ligand_{position}",
                    group,
                    False,
                    "ligand",
                )
                for position, group in ligand_component_groups
            )
        for label, group, residue, object_role in rmsf_specs:
            out = root / "rmsf" / f"{label}.xvg"
            command = [
                gmx, "rmsf", "-s", str(analysis_reference),
                "-f", str(fitted_xtc), "-n", str(index), "-o", str(out),
                "-nofit",
            ]
            if residue:
                command.append("-res")
            run(
                label, command, out, f"{groups[group]}\n",
                analysis="rmsf",
                target=label,
                output_provenance=make_provenance(
                    "rmsf",
                    object_a=molecular_object(group, object_role),
                    measure_selection=group,
                    fit_group="Backbone",
                    reference="Backbone-fitted preprocessed trajectory",
                    metric=(
                        "per-residue root-mean-square fluctuation"
                        if residue else "per-atom root-mean-square fluctuation"
                    ),
                    unit="nm",
                ),
            )
        for ligand_group in ligand_groups:
            label = ligand_label(ligand_group)
            out = root / "rmsf" / f"{label}_atoms.xvg"
            run(
                f"{ligand_group} RMSF",
                [gmx, "rmsf", "-s", str(analysis_reference),
                 "-f", str(fitted_xtc), "-n", str(index), "-o", str(out),
                 "-nofit"],
                out,
                f"{groups[ligand_group]}\n",
                analysis="rmsf",
                target=f"{label}_atoms",
                output_provenance=make_provenance(
                    "rmsf",
                    object_a=molecular_object(ligand_group, "ligand"),
                    measure_selection=ligand_group,
                    fit_group="Backbone",
                    reference="Backbone-fitted preprocessed trajectory",
                    metric="per-atom root-mean-square fluctuation",
                    unit="nm",
                ),
            )
    if options.get("gyration", True):
        for label, group in (("receptor", receptor), ("complex", "Complex")):
            out = root / "gyration" / f"{label}.xvg"
            run(
                label,
                [gmx, "gyrate", "-s", str(tpr), "-f", str(fitted_xtc),
                 "-n", str(index), "-o", str(out)],
                out,
                f"{groups[group]}\n",
                analysis="gyration",
                target=label,
                output_provenance=make_provenance(
                    "gyration",
                    object_a=molecular_object(
                        group, "complex" if group == "Complex" else "receptor",
                    ),
                    measure_selection=group,
                    reference="center of mass of the selected group in each frame",
                    metric="mass-weighted radius of gyration",
                    unit="nm",
                ),
            )
    if options.get("hbond", True) and ligand_groups:
        hbond_dir = root / "hbond"
        hbond_dir.mkdir(parents=True, exist_ok=True)
        for ligand_group in ligand_groups:
            label = ligand_label(ligand_group)
            out = hbond_dir / f"receptor_{label}_count.xvg"
            dist = hbond_dir / f"receptor_{label}_distance_distribution.xvg"
            angle = hbond_dir / f"receptor_{label}_angle_distribution.xvg"
            hbond_common = make_provenance(
                "hbond",
                object_a=molecular_object(receptor, "receptor"),
                object_b=molecular_object(ligand_group, "ligand"),
                measure_selection=[receptor, ligand_group],
                fit_group="Backbone",
                reference="Backbone-fitted preprocessed trajectory",
                metric="inter-group hydrogen bonds",
                unit="mixed; see per-output metric",
            )
            hbond_details = {
                out: {
                    **hbond_common,
                    "metric": "hydrogen-bond count per frame",
                    "unit": "count",
                },
                dist: {
                    **hbond_common,
                    "metric": "hydrogen-bond donor-acceptor distance distribution",
                    "unit": "nm",
                },
                angle: {
                    **hbond_common,
                    "metric": "hydrogen-bond angle distribution",
                    "unit": "degrees",
                },
            }
            ok, error = run_optional(
                [gmx, "hbond", "-s", str(tpr), "-f", str(fitted_xtc), "-n", str(index),
                         "-r", f'group "{receptor}"', "-t", f'group "{ligand_group}"', "-num", str(out),
                         "-dist", str(dist), "-ang", str(angle)] + trajectory_time_args,
                cwd=hbond_dir, inputs=[tpr, fitted_xtc, index], outputs=[out, dist, angle],
                env=analysis_env,
            )
            if ok:
                produced.extend([out, dist, angle])
                record_outcome(
                    "hbond", f"receptor-{ligand_group}", "produced",
                    output_paths=[out, dist, angle],
                    details=hbond_details,
                    common_provenance=hbond_common,
                )
            else:
                if _hbond_not_applicable(error):
                    warnings.append(
                        f"receptor-{ligand_group} hydrogen bonds not applicable: "
                        "selected ligand group has no detectable donor or "
                        "acceptor atoms"
                    )
                    record_outcome(
                        "hbond",
                        f"receptor-{ligand_group}",
                        "not-applicable",
                        common_provenance=hbond_common,
                        reason=(
                            "selected ligand group has no detectable "
                            "hydrogen-bond donor or acceptor atoms"
                        ),
                    )
                    continue
                # GROMACS 2024+ provides the selection implementation and retains
                # hbond-legacy as a compatibility fallback.
                legacy_error = None
                for subcommand in ("hbond-legacy",):
                    legacy_command = [
                        gmx, subcommand, "-s", str(tpr), "-f", str(fitted_xtc),
                        "-n", str(index), "-num", str(out), "-dist", str(dist),
                        "-ang", str(angle),
                    ]
                    legacy_command.extend([
                        "-nomerge", "-nthreads", str(analysis_threads),
                    ])
                    ok_legacy, legacy_error = run_optional(
                        legacy_command + trajectory_time_args,
                        cwd=hbond_dir, inputs=[tpr, fitted_xtc, index], outputs=[out, dist, angle],
                        stdin=f"{groups[receptor]}\n{groups[ligand_group]}\n",
                        env=analysis_env,
                    )
                    if ok_legacy:
                        produced.extend([out, dist, angle])
                        record_outcome(
                            "hbond", f"receptor-{ligand_group}", "produced",
                            output_paths=[out, dist, angle],
                            details=hbond_details,
                            common_provenance={
                                **hbond_common,
                                "parameters": {
                                    "implementation": "hbond-legacy",
                                    "merge": False,
                                    "threads": analysis_threads,
                                },
                            },
                        )
                        break
                else:
                    concise_new = _concise_error(error)
                    concise_legacy = _concise_error(legacy_error)
                    warnings.append(
                        f"receptor-{ligand_group} hydrogen bonds failed: "
                        f"selection={concise_new}; legacy={concise_legacy}"
                    )
                    record_outcome(
                        "hbond",
                        f"receptor-{ligand_group}",
                        "failed",
                        common_provenance=hbond_common,
                        reason=(
                            f"selection implementation: {concise_new}; "
                            f"legacy implementation: {concise_legacy}"
                        ),
                    )
    elif options.get("hbond", True):
        record_outcome(
            "hbond",
            "receptor-ligand",
            "not-applicable",
            common_provenance=make_provenance(
                "hbond",
                object_a=molecular_object(receptor, "receptor"),
                measure_selection=receptor,
                fit_group="Backbone",
                reference="Backbone-fitted preprocessed trajectory",
                metric="inter-group hydrogen bonds",
                unit="count",
            ),
            reason="no ligand analysis group was detected",
        )
    if (options.get("distance", True) or options.get("contacts", True)) and ligand_groups:
        batch_distance = bool(
            len(ligand_groups) > 1
            and options.get("prefer_batch_distance", True)
            and features.get("distance_selection_file")
            and features.get("distance_all_output")
        )
        batch_contacts = bool(
            len(ligand_groups) > 1
            and options.get("prefer_batch_mindist", True)
            and features.get("mindist_multiple_groups")
            and features.get("mindist_distance_output")
            and features.get("mindist_contact_output")
        )
        distance_fallback = bool(
            options.get("distance", True)
            and len(ligand_groups) > 1
            and options.get("prefer_batch_distance", True)
            and not batch_distance
        )
        contacts_fallback = bool(
            options.get("contacts", True)
            and len(ligand_groups) > 1
            and options.get("prefer_batch_mindist", True)
            and not batch_contacts
        )
        if distance_fallback:
            fallback_reasons.append(
                "distance batch unavailable: current GROMACS help probe did not "
                "confirm both -sf and -oall"
            )
        if contacts_fallback:
            fallback_reasons.append(
                "mindist batch unavailable: current GROMACS help probe did not "
                "confirm -ng, -od and -on"
            )

        distance_done = False
        if options.get("distance", True) and batch_distance:
            distance_dir = root / "distance"
            selection_file = write_distance_selection_file(
                distance_dir / "receptor_ligand_distance.sel",
                receptor,
                ligand_groups,
            )
            batch_output = distance_dir / "receptor_ligands_com_distance.xvg"
            targets = [
                distance_dir / f"receptor_{ligand_label(group)}_com.xvg"
                for group in ligand_groups
            ]
            distance_batch_provenance = make_provenance(
                "distance",
                object_a=molecular_object(receptor, "receptor"),
                object_b={
                    "name": ", ".join(ligand_groups),
                    "role": "ligand-set",
                    "group": list(ligand_groups),
                    "group_index": [groups[group] for group in ligand_groups],
                },
                measure_selection=[
                    f"COM({receptor}) to COM({group})"
                    for group in ligand_groups
                ],
                fit_group="Backbone",
                reference="Backbone-fitted preprocessed trajectory",
                metric="center-of-mass separation",
                unit="nm",
                parameters={"execution_mode": "batch"},
            )
            ok, error = run_optional(
                [
                    gmx, "distance", "-s", str(tpr), "-f", str(fitted_xtc),
                    "-n", str(index), "-sf", str(selection_file),
                    "-oall", str(batch_output),
                ] + trajectory_time_args,
                cwd=distance_dir,
                inputs=[
                    tpr, fitted_xtc, index, selection_file,
                    *([capabilities_record] if capabilities_record else []),
                ],
                outputs=[batch_output],
                env=analysis_env,
            )
            if ok:
                try:
                    split_outputs = split_batch_xvg(
                        batch_output, ligand_groups, targets,
                    )
                except (OSError, ValueError) as exc:
                    error = str(exc)
                else:
                    produced.extend([batch_output, *split_outputs])
                    details: dict[Path, Mapping[str, Any]] = {
                        batch_output: distance_batch_provenance,
                    }
                    for group, target in zip(ligand_groups, split_outputs):
                        details[target] = make_provenance(
                            "distance",
                            object_a=molecular_object(receptor, "receptor"),
                            object_b=molecular_object(group, "ligand"),
                            measure_selection=f"COM({receptor}) to COM({group})",
                            fit_group="Backbone",
                            reference="Backbone-fitted preprocessed trajectory",
                            metric="center-of-mass separation",
                            unit="nm",
                            parameters={
                                "execution_mode": "batch",
                                "batch_source": str(batch_output),
                            },
                        )
                    record_outcome(
                        "distance", "receptor-all-ligands", "produced",
                        output_paths=[batch_output, *split_outputs],
                        details=details,
                        common_provenance=distance_batch_provenance,
                    )
                    distance_mode = "batch"
                    distance_done = True
            if not distance_done:
                reason = (
                    "distance batch fallback: "
                    f"{_concise_error(error or 'unknown batch failure')}"
                )
                warnings.append(reason)
                fallback_reasons.append(reason)
                distance_fallback = True

        if options.get("distance", True) and not distance_done:
            distance_mode = (
                "per_ligand_fallback" if distance_fallback else "per_ligand"
            )
            for ligand_group in ligand_groups:
                label = ligand_label(ligand_group)
                out = root / "distance" / f"receptor_{label}_com.xvg"
                run(
                    f"receptor-{ligand_group} COM distance",
                    [
                        gmx, "distance", "-s", str(tpr), "-f", str(fitted_xtc),
                        "-n", str(index), "-select",
                        f"com of group {_selection_group(receptor)} plus "
                        f"com of group {_selection_group(ligand_group)}",
                        "-oall", str(out),
                    ],
                    out,
                    analysis="distance",
                    target=f"receptor-{ligand_group}",
                    output_provenance=make_provenance(
                        "distance",
                        object_a=molecular_object(receptor, "receptor"),
                        object_b=molecular_object(ligand_group, "ligand"),
                        measure_selection=(
                            f"COM({receptor}) to COM({ligand_group})"
                        ),
                        fit_group="Backbone",
                        reference="Backbone-fitted preprocessed trajectory",
                        metric="center-of-mass separation",
                        unit="nm",
                        parameters={"execution_mode": distance_mode},
                    ),
                )

        contacts_done = False
        if options.get("contacts", True) and batch_contacts:
            contacts_dir = root / "contacts"
            contacts_dir.mkdir(parents=True, exist_ok=True)
            minimum_batch = contacts_dir / "receptor_ligands_minimum_distance.xvg"
            count_batch = contacts_dir / "receptor_ligands_contact_count.xvg"
            minimum_targets = [
                contacts_dir / f"receptor_{ligand_label(group)}_minimum_distance.xvg"
                for group in ligand_groups
            ]
            count_targets = [
                contacts_dir / f"receptor_{ligand_label(group)}_contact_count.xvg"
                for group in ligand_groups
            ]
            contacts_batch_provenance = make_provenance(
                "contacts",
                object_a=molecular_object(receptor, "receptor"),
                object_b={
                    "name": ", ".join(ligand_groups),
                    "role": "ligand-set",
                    "group": list(ligand_groups),
                    "group_index": [groups[group] for group in ligand_groups],
                },
                measure_selection=[
                    f"{receptor} versus {group}" for group in ligand_groups
                ],
                fit_group="Backbone",
                reference="Backbone-fitted preprocessed trajectory",
                metric="minimum atom-pair distance and contacts within cutoff",
                unit="mixed; see per-output metric",
                parameters={"cutoff_nm": 0.45, "execution_mode": "batch"},
            )
            ok, error = run_optional(
                [
                    gmx, "mindist", "-s", str(tpr), "-f", str(fitted_xtc),
                    "-n", str(index), "-ng", str(len(ligand_groups)),
                    "-od", str(minimum_batch), "-on", str(count_batch),
                    "-d", "0.45",
                ] + trajectory_time_args,
                cwd=contacts_dir,
                inputs=[
                    tpr, fitted_xtc, index,
                    *([capabilities_record] if capabilities_record else []),
                ],
                outputs=[minimum_batch, count_batch],
                stdin=(
                    f"{groups[receptor]}\n"
                    + "".join(f"{groups[group]}\n" for group in ligand_groups)
                ),
                env=analysis_env,
            )
            if ok:
                try:
                    minimum_outputs = split_batch_xvg(
                        minimum_batch, ligand_groups, minimum_targets,
                    )
                    count_outputs = split_batch_xvg(
                        count_batch, ligand_groups, count_targets,
                    )
                except (OSError, ValueError) as exc:
                    error = str(exc)
                else:
                    produced.extend([
                        minimum_batch, count_batch,
                        *minimum_outputs, *count_outputs,
                    ])
                    details = {
                        minimum_batch: {
                            **contacts_batch_provenance,
                            "metric": "minimum atom-pair distance",
                            "unit": "nm",
                        },
                        count_batch: {
                            **contacts_batch_provenance,
                            "metric": "atom-pair contact count within 0.45 nm",
                            "unit": "count",
                        },
                    }
                    for group, minimum_target, count_target in zip(
                        ligand_groups, minimum_outputs, count_outputs,
                    ):
                        per_group = make_provenance(
                            "contacts",
                            object_a=molecular_object(receptor, "receptor"),
                            object_b=molecular_object(group, "ligand"),
                            measure_selection=f"{receptor} versus {group}",
                            fit_group="Backbone",
                            reference="Backbone-fitted preprocessed trajectory",
                            metric="minimum atom-pair distance and contact count",
                            unit="mixed; see per-output metric",
                            parameters={
                                "cutoff_nm": 0.45,
                                "execution_mode": "batch",
                            },
                        )
                        details[minimum_target] = {
                            **per_group,
                            "metric": "minimum atom-pair distance",
                            "unit": "nm",
                        }
                        details[count_target] = {
                            **per_group,
                            "metric": "atom-pair contact count within 0.45 nm",
                            "unit": "count",
                        }
                    record_outcome(
                        "contacts", "receptor-all-ligands", "produced",
                        output_paths=[
                            minimum_batch, count_batch,
                            *minimum_outputs, *count_outputs,
                        ],
                        details=details,
                        common_provenance=contacts_batch_provenance,
                    )
                    contact_mode = "batch"
                    contacts_done = True
            if not contacts_done:
                reason = (
                    "mindist batch fallback: "
                    f"{_concise_error(error or 'unknown batch failure')}"
                )
                warnings.append(reason)
                fallback_reasons.append(reason)
                contacts_fallback = True

        if options.get("contacts", True) and not contacts_done:
            contact_mode = (
                "per_ligand_fallback" if contacts_fallback else "per_ligand"
            )
            for ligand_group in ligand_groups:
                label = ligand_label(ligand_group)
                contacts_dir = root / "contacts"
                minimum = contacts_dir / f"receptor_{label}_minimum_distance.xvg"
                count = contacts_dir / f"receptor_{label}_contact_count.xvg"
                contacts_dir.mkdir(parents=True, exist_ok=True)
                ok, error = run_optional(
                    [
                        gmx, "mindist", "-s", str(tpr), "-f", str(fitted_xtc),
                        "-n", str(index), "-od", str(minimum), "-on", str(count),
                        "-d", "0.45",
                    ] + trajectory_time_args,
                    cwd=contacts_dir,
                    inputs=[tpr, fitted_xtc, index],
                    outputs=[minimum, count],
                    stdin=f"{groups[receptor]}\n{groups[ligand_group]}\n",
                    env=analysis_env,
                )
                if ok:
                    produced.extend([minimum, count])
                    contact_common = make_provenance(
                        "contacts",
                        object_a=molecular_object(receptor, "receptor"),
                        object_b=molecular_object(ligand_group, "ligand"),
                        measure_selection=f"{receptor} versus {ligand_group}",
                        fit_group="Backbone",
                        reference="Backbone-fitted preprocessed trajectory",
                        metric="minimum atom-pair distance and contacts within cutoff",
                        unit="mixed; see per-output metric",
                        parameters={
                            "cutoff_nm": 0.45,
                            "execution_mode": contact_mode,
                        },
                    )
                    record_outcome(
                        "contacts", f"receptor-{ligand_group}", "produced",
                        output_paths=[minimum, count],
                        details={
                            minimum: {
                                **contact_common,
                                "metric": "minimum atom-pair distance",
                                "unit": "nm",
                            },
                            count: {
                                **contact_common,
                                "metric": "atom-pair contact count within 0.45 nm",
                                "unit": "count",
                            },
                        },
                        common_provenance=contact_common,
                    )
                else:
                    concise = _concise_error(error)
                    warnings.append(
                        f"receptor-{ligand_group} minimum distance/contact count: "
                        f"{concise}"
                    )
                    record_outcome(
                        "contacts", f"receptor-{ligand_group}", "failed",
                        common_provenance=make_provenance(
                            "contacts",
                            object_a=molecular_object(receptor, "receptor"),
                            object_b=molecular_object(ligand_group, "ligand"),
                            measure_selection=f"{receptor} versus {ligand_group}",
                            fit_group="Backbone",
                            reference="Backbone-fitted preprocessed trajectory",
                            metric=(
                                "minimum atom-pair distance and contacts "
                                "within 0.45 nm"
                            ),
                            unit="mixed",
                            parameters={
                                "cutoff_nm": 0.45,
                                "execution_mode": contact_mode,
                            },
                        ),
                        reason=concise,
                    )
    elif options.get("distance", True) or options.get("contacts", True):
        for analysis_name, metric, unit in (
            ("distance", "center-of-mass separation", "nm"),
            ("contacts", "minimum atom-pair distance and contact count", "mixed"),
        ):
            if not options.get(analysis_name, True):
                continue
            record_outcome(
                analysis_name,
                "receptor-ligand",
                "not-applicable",
                common_provenance=make_provenance(
                    analysis_name,
                    object_a=molecular_object(receptor, "receptor"),
                    measure_selection=receptor,
                    fit_group="Backbone",
                    reference="Backbone-fitted preprocessed trajectory",
                    metric=metric,
                    unit=unit,
                ),
                reason="no ligand analysis group was detected",
            )
    if options.get("sasa", True):
        sasa_specs = [("receptor", receptor), ("complex", "Complex")]
        sasa_specs.extend((ligand_label(group), group) for group in ligand_groups)
        for label, group in sasa_specs:
            out = root / "sasa" / f"{label}.xvg"
            run(
                label,
                [gmx, "sasa", "-s", str(tpr), "-f", str(fitted_xtc),
                 "-n", str(index), "-surface", f'group "{group}"',
                 "-output", f'group "{group}"', "-o", str(out)],
                out,
                analysis="sasa",
                target=label,
                output_provenance=make_provenance(
                    "sasa",
                    object_a=molecular_object(
                        group,
                        (
                            "ligand" if group.startswith("Ligand")
                            else ("complex" if group == "Complex" else "receptor")
                        ),
                    ),
                    measure_selection=group,
                    fit_group="Backbone",
                    reference="Backbone-fitted preprocessed trajectory",
                    metric="solvent-accessible surface area",
                    unit="nm^2",
                ),
            )

    if options.get("secondary_structure", True):
        secondary = root / "secondary_structure"
        secondary.mkdir(parents=True, exist_ok=True)
        assignment, count = secondary / "secondary_structure.dat", secondary / "secondary_structure_count.xvg"
        dssp_available = bool(features.get("dssp_command", True))
        legacy_dssp_available = bool(features.get("do_dssp_command", False))
        if dssp_available:
            ok, error = run_optional(
                [gmx, "dssp", "-s", str(tpr), "-f", str(fitted_xtc), "-n", str(index),
                         "-sel", f'group "{receptor}"', "-hmode", "dssp", "-o", str(assignment), "-num", str(count)] + trajectory_time_args,
                cwd=secondary, inputs=[tpr, fitted_xtc, index], outputs=[assignment, count],
                env=analysis_env,
            )
        else:
            ok, error = False, "gmx dssp is unavailable in the detected GROMACS build"
        if ok:
            produced.extend([assignment, count])
            secondary_common = make_provenance(
                "secondary_structure",
                object_a=molecular_object(receptor, "receptor"),
                measure_selection=receptor,
                fit_group="Backbone",
                reference="Backbone-fitted preprocessed trajectory",
                metric="DSSP secondary-structure assignment",
                unit="categorical assignment / residue count",
                parameters={"implementation": "gmx dssp"},
            )
            record_outcome(
                "secondary_structure", receptor, "produced",
                output_paths=[assignment, count],
                details={
                    assignment: {
                        **secondary_common,
                        "metric": "per-frame per-residue DSSP assignment",
                        "unit": "categorical assignment",
                    },
                    count: {
                        **secondary_common,
                        "metric": "secondary-structure residue count by class",
                        "unit": "count",
                    },
                },
                common_provenance=secondary_common,
            )
        else:
            legacy_matrix = secondary / "secondary_structure.xpm"
            if legacy_dssp_available:
                ok_legacy, legacy_error = run_optional(
                    [gmx, "do_dssp", "-s", str(tpr), "-f", str(fitted_xtc), "-n", str(index),
                             "-o", str(legacy_matrix), "-sc", str(count)] + trajectory_time_args,
                    cwd=secondary, inputs=[tpr, fitted_xtc, index], outputs=[legacy_matrix, count],
                    stdin=f"{groups[receptor]}\n",
                    env=analysis_env,
                )
            else:
                ok_legacy, legacy_error = (
                    False,
                    "gmx do_dssp is unavailable in the detected GROMACS build",
                )
            if ok_legacy:
                produced.extend([legacy_matrix, count])
                secondary_common = make_provenance(
                    "secondary_structure",
                    object_a=molecular_object(receptor, "receptor"),
                    measure_selection=receptor,
                    fit_group="Backbone",
                    reference="Backbone-fitted preprocessed trajectory",
                    metric="DSSP secondary-structure assignment",
                    unit="categorical assignment / residue count",
                    parameters={"implementation": "gmx do_dssp"},
                )
                record_outcome(
                    "secondary_structure", receptor, "produced",
                    output_paths=[legacy_matrix, count],
                    details={
                        legacy_matrix: {
                            **secondary_common,
                            "metric": "per-frame per-residue DSSP assignment",
                            "unit": "categorical assignment",
                        },
                        count: {
                            **secondary_common,
                            "metric": "secondary-structure residue count by class",
                            "unit": "count",
                        },
                    },
                    common_provenance=secondary_common,
                )
            else:
                concise = (
                    f"gmx dssp: {_concise_error(error)}; "
                    f"gmx do_dssp: {_concise_error(legacy_error)}"
                )
                warnings.append(f"secondary structure: {concise}")
                record_outcome(
                    "secondary_structure", receptor, "failed",
                    common_provenance=make_provenance(
                        "secondary_structure",
                        object_a=molecular_object(receptor, "receptor"),
                        measure_selection=receptor,
                        fit_group="Backbone",
                        reference="Backbone-fitted preprocessed trajectory",
                        metric="DSSP secondary-structure assignment",
                        unit="categorical assignment / residue count",
                    ),
                    reason=concise,
                )

    # Thermodynamic observables are read from EDR, not inferred from coordinates.
    # Standalone analyses may run without an EDR (e.g. TPR + XTC only); skip
    # cleanly in that case instead of failing on a missing input file.
    if edr is not None and Path(edr).is_file():
        thermodynamics = root / "thermodynamics"
        thermodynamics.mkdir(parents=True, exist_ok=True)
        energy_terms = (
            ("temperature", "Temperature", "K"),
            ("pressure", "Pressure", "bar"),
            ("density", "Density", "kg/m^3"),
            ("potential_energy", "Potential", "kJ/mol"),
            ("total_energy", "Total-Energy", "kJ/mol"),
            ("kinetic_energy", "Kinetic-En.", "kJ/mol"),
            ("volume", "Volume", "nm^3"),
            ("conserved_energy", "Conserved-En.", "kJ/mol"),
        )
        for label, term, unit in energy_terms:
            energy_out = thermodynamics / f"{label}.xvg"
            ok, error = run_optional(
                [gmx, "energy", "-f", str(edr), "-o", str(energy_out)] + energy_time_args,
                cwd=thermodynamics, inputs=[edr], outputs=[energy_out], stdin=f"{term}\n0\n",
                env=analysis_env,
            )
            if ok:
                produced.append(energy_out)
                record_outcome(
                    "thermodynamics", label, "produced",
                    output_paths=[energy_out],
                    common_provenance=make_provenance(
                        "thermodynamics",
                        object_a={
                            "name": "complete simulated system",
                            "role": "system",
                            "group": "System",
                            "group_index": groups.get("System"),
                        },
                        measure_selection=f"EDR energy term {term}",
                        reference="observable recorded in the input EDR",
                        metric=label.replace("_", " "),
                        unit=unit,
                        parameters={"energy_term": term},
                    ),
                )
            else:
                concise = _concise_error(error)
                warnings.append(f"{label} extraction ({term}): {concise}")
                record_outcome(
                    "thermodynamics", label, "failed",
                    common_provenance=make_provenance(
                        "thermodynamics",
                        object_a={
                            "name": "complete simulated system",
                            "role": "system",
                            "group": "System",
                            "group_index": groups.get("System"),
                        },
                        measure_selection=f"EDR energy term {term}",
                        reference="observable recorded in the input EDR",
                        metric=label.replace("_", " "),
                        unit=unit,
                        parameters={"energy_term": term},
                    ),
                    reason=concise,
                )
    else:
        warnings.append("thermodynamic energy extraction skipped: no EDR file provided")
        record_outcome(
            "thermodynamics", "energy-observables", "upstream-missing",
            common_provenance=make_provenance(
                "thermodynamics",
                object_a={
                    "name": "complete simulated system",
                    "role": "system",
                    "group": "System",
                    "group_index": groups.get("System"),
                },
                measure_selection="EDR energy terms",
                reference="input EDR",
                metric="temperature, pressure, density, energy, and volume observables",
                unit="mixed",
            ),
            reason="no EDR file was provided",
        )

    if options.get("pca", True):
        pca = root / "pca"
        pca.mkdir(parents=True, exist_ok=True)
        eigenval, eigenvec, pc12 = pca / "eigenval.xvg", pca / "eigenvec.trr", pca / "pc1_pc2.xvg"
        ok, error = run_optional(
            [gmx, "covar", "-s", str(tpr), "-f", str(heavy_trajectory), "-n", str(index),
                     "-o", str(eigenval), "-v", str(eigenvec)] + trajectory_time_args,
            cwd=pca, inputs=[tpr, heavy_trajectory, index], outputs=[eigenval, eigenvec],
            stdin=f"{groups['Backbone']}\n{groups['Backbone']}\n",
            env=analysis_env,
        )
        if ok:
            produced.extend([eigenval, eigenvec])
            pca_basis = make_provenance(
                "pca",
                object_a=molecular_object("Backbone", "receptor-backbone"),
                measure_selection="Backbone Cartesian coordinates",
                fit_group="Backbone",
                reference="average structure used by gmx covar",
                metric="mass-weighted Cartesian covariance eigenbasis",
                unit="mixed; eigenvalues nm^2 and eigenvectors normalized",
            )
            record_outcome(
                "pca", "covariance-basis", "produced",
                output_paths=[eigenval, eigenvec],
                details={
                    eigenval: {
                        **pca_basis,
                        "metric": "covariance eigenvalue spectrum",
                        "unit": "nm^2",
                    },
                    eigenvec: {
                        **pca_basis,
                        "metric": "covariance eigenvectors and average structure",
                        "unit": "normalized eigenvector coordinates",
                    },
                },
                common_provenance=pca_basis,
            )
            ok2, error2 = run_optional(
                [gmx, "anaeig", "-s", str(analysis_reference), "-f", str(heavy_trajectory), "-n", str(index),
                         "-v", str(eigenvec), "-first", "1", "-last", "2", "-2d", str(pc12)] + trajectory_time_args,
                cwd=pca, inputs=[analysis_reference, heavy_trajectory, index, eigenvec], outputs=[pc12],
                # GROMACS releases differ in whether anaeig requests one group
                # or both a fit and projection group.  Supplying the audited
                # Backbone index twice is safe when only one prompt is read and
                # prevents the "Cannot read from input" EOF seen in v0.5.17.
                stdin=(
                    f"{groups['Backbone']}\n"
                    f"{groups['Backbone']}\n"
                ),
                env=analysis_env,
            )
            projection_provenance = make_provenance(
                "pca",
                object_a=molecular_object("Backbone", "receptor-backbone"),
                object_b={
                    "name": "principal components 1 and 2",
                    "role": "covariance-basis",
                    "group": "PC1/PC2",
                    "group_index": None,
                },
                measure_selection="Backbone Cartesian coordinates",
                fit_group="Backbone",
                reference="gmx covar eigenvectors computed from the same trajectory window",
                metric="trajectory projection onto principal components 1 and 2",
                unit="nm",
                parameters={"first_component": 1, "last_component": 2},
            )
            if ok2:
                produced.append(pc12)
                record_outcome(
                    "pca", "pc1-pc2-projection", "produced",
                    output_paths=[pc12],
                    common_provenance=projection_provenance,
                )
            else:
                concise = _concise_error(error2)
                warnings.append(f"PCA projection: {concise}")
                record_outcome(
                    "pca", "pc1-pc2-projection", "failed",
                    common_provenance=projection_provenance,
                    reason=concise,
                )
        else:
            concise = _concise_error(error)
            warnings.append(f"PCA covariance: {concise}")
            pca_basis = make_provenance(
                "pca",
                object_a=molecular_object("Backbone", "receptor-backbone"),
                measure_selection="Backbone Cartesian coordinates",
                fit_group="Backbone",
                reference="average structure used by gmx covar",
                metric="mass-weighted Cartesian covariance eigenbasis",
                unit="mixed",
            )
            record_outcome(
                "pca", "covariance-basis", "failed",
                common_provenance=pca_basis,
                reason=concise,
            )
            record_outcome(
                "pca", "pc1-pc2-projection", "upstream-missing",
                common_provenance=make_provenance(
                    "pca",
                    object_a=molecular_object("Backbone", "receptor-backbone"),
                    object_b={
                        "name": "principal components 1 and 2",
                        "role": "covariance-basis",
                        "group": "PC1/PC2",
                        "group_index": None,
                    },
                    measure_selection="Backbone Cartesian coordinates",
                    fit_group="Backbone",
                    reference="gmx covar eigenvectors",
                    metric="trajectory projection onto principal components 1 and 2",
                    unit="nm",
                ),
                reason="PCA covariance eigenvectors were not produced",
            )
    if options.get("clustering", True):
        cluster = root / "clustering"
        cluster.mkdir(parents=True, exist_ok=True)
        out = cluster / "cluster_sizes.xvg"
        ok, error = run_optional(
            [gmx, "cluster", "-s", str(tpr), "-f", str(heavy_trajectory), "-n", str(index),
                     "-method", "gromos", "-cutoff", "0.2", "-sz", str(out),
                     "-cl", str(cluster / "representatives.pdb"), "-g", str(cluster / "cluster.log")] + trajectory_time_args,
            cwd=cluster, inputs=[tpr, heavy_trajectory, index], outputs=[out],
            stdin=f"{groups['Backbone']}\n{groups['Backbone']}\n",
            env=analysis_env,
        )
        clustering_provenance = make_provenance(
            "clustering",
            object_a=molecular_object("Backbone", "receptor-backbone"),
            measure_selection="Backbone",
            fit_group="Backbone",
            reference="Backbone-fitted preprocessed trajectory",
            metric="GROMOS RMSD clustering and cluster population",
            unit="frames",
            parameters={"method": "gromos", "rmsd_cutoff_nm": 0.2},
        )
        if ok:
            produced.append(out)
            record_outcome(
                "clustering", "backbone-gromos", "produced",
                output_paths=[out],
                common_provenance=clustering_provenance,
            )
        else:
            concise = _concise_error(error)
            warnings.append(f"clustering: {concise}")
            record_outcome(
                "clustering", "backbone-gromos", "failed",
                common_provenance=clustering_provenance,
                reason=concise,
            )

    # Cα dynamic cross-correlation matrix (DCCM): the ASCII covariance is turned
    # into a normalized N x N correlation map by the post-processing step.
    matrices: dict[str, Any] = {}
    if options.get("dccm", True) and groups.get("C-alpha") is not None:
        dccm_dir = root / "dccm"
        dccm_dir.mkdir(parents=True, exist_ok=True)
        covar_ascii = dccm_dir / "calpha_covariance.dat"
        ok, error = run_optional(
            [gmx, "covar", "-s", str(tpr), "-f", str(heavy_trajectory), "-n", str(index),
                     "-ascii", str(covar_ascii), "-o", str(dccm_dir / "eigenval.xvg"),
                     "-v", str(dccm_dir / "eigenvec.trr")] + trajectory_time_args,
            cwd=dccm_dir, inputs=[tpr, heavy_trajectory, index], outputs=[covar_ascii],
            stdin=f"{groups['C-alpha']}\n{groups['C-alpha']}\n",
            env=analysis_env,
        )
        dccm_provenance = make_provenance(
            "dccm",
            object_a=molecular_object("C-alpha", "receptor-c-alpha"),
            object_b=molecular_object("C-alpha", "receptor-c-alpha"),
            measure_selection="all C-alpha atom pairs",
            fit_group="C-alpha",
            reference="mean C-alpha coordinates in the selected trajectory window",
            metric="Cartesian covariance used to derive dynamic cross-correlation",
            unit="nm^2",
        )
        if ok:
            produced.append(covar_ascii)
            matrices["dccm_covariance"] = str(covar_ascii)
            record_outcome(
                "dccm", "calpha-pair-matrix", "produced",
                output_paths=[covar_ascii],
                common_provenance=dccm_provenance,
            )
        else:
            concise = _concise_error(error)
            warnings.append(f"DCCM covariance (gmx covar): {concise}")
            record_outcome(
                "dccm", "calpha-pair-matrix", "failed",
                common_provenance=dccm_provenance,
                reason=concise,
            )
    elif options.get("dccm", True):
        record_outcome(
            "dccm", "calpha-pair-matrix", "not-applicable",
            common_provenance=make_provenance(
                "dccm",
                object_a=molecular_object(receptor, "receptor"),
                measure_selection="C-alpha",
                fit_group="C-alpha",
                reference="mean C-alpha coordinates in the selected trajectory window",
                metric="dynamic cross-correlation matrix",
                unit="dimensionless correlation",
            ),
            reason="the analysis index contains no C-alpha group",
        )

    # Residue mean smallest-distance / contact matrix (RDCM) via gmx mdmat.
    if options.get("residue_contact_matrix", True):
        contacts_dir = root / "contacts"
        contacts_dir.mkdir(parents=True, exist_ok=True)
        mdmat_xpm = contacts_dir / "residue_mean_smallest_distance.xpm"
        ok, error = run_optional(
            [gmx, "mdmat", "-s", str(analysis_reference), "-f", str(heavy_trajectory), "-n", str(index),
                     "-mean", str(mdmat_xpm), "-t", "1.5"] + trajectory_time_args,
            cwd=contacts_dir, inputs=[analysis_reference, heavy_trajectory, index], outputs=[mdmat_xpm],
            stdin=f"{groups[receptor]}\n",
            env=analysis_env,
        )
        residue_matrix_provenance = make_provenance(
            "residue_contact_matrix",
            object_a=molecular_object(receptor, "receptor-residues"),
            object_b=molecular_object(receptor, "receptor-residues"),
            measure_selection=f"all residue pairs within {receptor}",
            fit_group="Backbone",
            reference="Backbone-fitted preprocessed trajectory",
            metric="time-averaged smallest atom-pair distance for each residue pair",
            unit="nm",
            parameters={"matrix_threshold_nm": 1.5},
        )
        if ok:
            produced.append(mdmat_xpm)
            matrices["residue_distance_xpm"] = str(mdmat_xpm)
            record_outcome(
                "residue_contact_matrix", f"{receptor}-residue-pairs",
                "produced",
                output_paths=[mdmat_xpm],
                common_provenance=residue_matrix_provenance,
            )
        else:
            concise = _concise_error(error)
            warnings.append(f"residue distance matrix (gmx mdmat): {concise}")
            record_outcome(
                "residue_contact_matrix", f"{receptor}-residue-pairs",
                "failed",
                common_provenance=residue_matrix_provenance,
                reason=concise,
            )

    return {
        "produced": [str(path) for path in produced],
        "warnings": warnings,
        "matrices": matrices,
        "analysis_cpu_threads": analysis_threads,
        "distance_execution_mode": distance_mode,
        "contact_execution_mode": contact_mode,
        "batch_fallback_reasons": fallback_reasons,
        "gromacs_analysis_features": features,
        "analysis_outcomes": analysis_outcomes,
        "provenance": provenance,
    }
