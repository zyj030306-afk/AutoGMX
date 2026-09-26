"""Resolved GROMACS command values shared by execution and provenance."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence


@dataclass(frozen=True)
class ResolvedAnalysisCommand:
    argv: tuple[str, ...]
    backend: str
    subcommand: str
    pbc_flag: str | None
    fit_flags: tuple[str, ...]
    mass_weighting: bool
    selection_mode: str
    measurement_pbc_flag: str | None = None
    rmpbc_flag: str | None = None
    metric_pbc_policy: Mapping[str, object] | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "argv": list(self.argv),
            "backend": self.backend,
            "subcommand": self.subcommand,
            "pbc_flag": self.pbc_flag,
            "fit_flags": list(self.fit_flags),
            "fit_flag": list(self.fit_flags),
            "mass_weighting": self.mass_weighting,
            "selection_mode": self.selection_mode,
            "measurement_pbc_flag": self.measurement_pbc_flag,
            "rmpbc_flag": self.rmpbc_flag,
            "metric_pbc_policy": (
                dict(self.metric_pbc_policy) if self.metric_pbc_policy else None
            ),
        }


def resolve_analysis_command(
    command: Sequence[str],
    *,
    pbc_disable_flag: str | None = None,
    coordinate_input: bool = False,
    backend: str = "gromacs-cli",
    metric_pbc_policy: Mapping[str, object] | None = None,
) -> ResolvedAnalysisCommand:
    """Resolve all scientifically relevant flags before subprocess execution."""

    argv = [str(item) for item in command]
    subcommand = argv[1] if len(argv) > 1 else ""
    selected_pbc_flag = None
    if coordinate_input and pbc_disable_flag and pbc_disable_flag not in argv:
        argv.append(str(pbc_disable_flag))
        selected_pbc_flag = str(pbc_disable_flag)
    elif coordinate_input and pbc_disable_flag and pbc_disable_flag in argv:
        selected_pbc_flag = str(pbc_disable_flag)
    fit_flags: list[str] = []
    for index, item in enumerate(argv):
        if item in {"-nofit", "-fit"}:
            fit_flags.append(item)
            if item == "-fit" and index + 1 < len(argv):
                fit_flags.append(argv[index + 1])
    measurement_pbc_flag = (
        "-nopbc" if "-nopbc" in argv else "-pbc" if "-pbc" in argv else None
    )
    rmpbc_flag = (
        "-normpbc" if "-normpbc" in argv else "-rmpbc" if "-rmpbc" in argv else None
    )
    if selected_pbc_flag is None:
        selected_pbc_flag = measurement_pbc_flag or rmpbc_flag
    if "-mwa" in argv:
        mass_weighting = True
    elif "-nomw" in argv:
        mass_weighting = False
    else:
        mass_weighting = False
    if "-sel" in argv or "-select" in argv or "-r" in argv and "-t" in argv:
        selection_mode = "modern-selection"
    elif "-n" in argv or subcommand.endswith("-legacy"):
        selection_mode = "index-groups"
    else:
        selection_mode = "none"
    return ResolvedAnalysisCommand(
        argv=tuple(argv),
        backend=str(backend),
        subcommand=subcommand,
        pbc_flag=selected_pbc_flag,
        fit_flags=tuple(fit_flags),
        mass_weighting=mass_weighting,
        selection_mode=selection_mode,
        measurement_pbc_flag=measurement_pbc_flag,
        rmpbc_flag=rmpbc_flag,
        metric_pbc_policy=dict(metric_pbc_policy) if metric_pbc_policy else None,
    )
