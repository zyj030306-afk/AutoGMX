"""Gaussian Cartesian input, MCPB template overrides and local execution."""

from __future__ import annotations

import math
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .errors import ConfigurationError, DependencyError, ValidationError

ELEMENTS = (
    "X H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn "
    "Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce "
    "Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn "
    "Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og"
).split()
METHOD = r"[A-Za-z][A-Za-z0-9-]*"
BASIS = r"[A-Za-z0-9][A-Za-z0-9+*-]*(?:\([A-Za-z0-9]+(?:,[A-Za-z0-9]+)*\))?"
THEORY = re.compile(rf"(?<!\S)({METHOD})/({BASIS})(?!\S)", re.I)
ROUTE = re.compile(r"^#[^\n]*(?:\n(?![ \t]*$)[^\n]+)*", re.M)
LINK = re.compile(r"^--Link1--[ \t]*$", re.I | re.M)
OPT = re.compile(r"(?<!\S)Opt(?:=?\(([^()]*)\)|=([A-Za-z0-9]+))?(?!\S)", re.I)
CHARGE = re.compile(r"^[ \t]*([+-]?\d+)[ \t]+(\d+)[ \t]*$", re.M)
STATE = re.compile(r"Charge\s*=\s*(-?\d+)\s+Multiplicity\s*=\s*(\d+)", re.I)
NORMAL = re.compile(r"^[ \t]*Normal termination of Gaussian\b[^\n]*", re.I | re.M)
CONVERGENCE = ("default", "loose", "tight", "verytight")


def integer(value, name, lower, upper):
    if isinstance(value, bool) or not re.fullmatch(r"[+-]?\d+", str(value)):
        raise ConfigurationError(f"Gaussian {name} must be an integer")
    number = int(value)
    if not lower <= number <= upper:
        raise ConfigurationError(f"Gaussian {name} must be between {lower} and {upper}")
    return number


@dataclass(frozen=True)
class GaussianSettings:
    method: str
    basis: str
    convergence: str
    max_cycles: int | None
    cores: int | None
    memory_mb: int | None

    @classmethod
    def from_config(cls, values, *, template=False):
        if not isinstance(values, Mapping):
            raise ConfigurationError("Gaussian conditions must be a mapping")
        method = str(values.get("method") or "")
        basis = str(values.get("basis") or "")
        # Older heme GUI versions stored this display prompt as a literal basis.
        if template and basis == "按审定方案设置" and method in ("", "B3LYP"):
            method, basis = "", ""
        if method or basis or not template:
            if not re.fullmatch(METHOD, method) or not re.fullmatch(BASIS, basis):
                raise ConfigurationError("Gaussian requires a single method and built-in basis, e.g. HF / STO-3G")
            if basis.lower() in {"gen", "genecp", "chkbasis"}:
                raise ConfigurationError("Custom basis sections require a reviewed MCPB template")
        convergence = str(values.get("convergence") or "default").lower()
        if convergence not in CONVERGENCE:
            raise ConfigurationError(f"Unsupported Gaussian optimization convergence: {convergence}")
        def resource(key, upper):
            value = values.get(key)
            return None if value is None else integer(value, key, 1, upper)
        return cls(method, basis, convergence, resource("max_cycles", 9999),
                   resource("cores", 1024), resource("memory_mb", 16_777_216))

    def apply(self, deck: str) -> str:
        def section(part):
            route = ROUTE.search(part)
            if not route:
                raise ValidationError("Gaussian template has no complete route section")
            keywords = route[0]
            if self.method:
                matches = list(THEORY.finditer(keywords))
                if len(matches) != 1:
                    raise ValidationError("Cannot uniquely replace the Gaussian method/basis in this route")
                keywords = THEORY.sub(f"{self.method}/{self.basis}", keywords, count=1)
            if self.convergence != "default" or self.max_cycles is not None:
                def optimize(match):
                    options = (match[1] or match[2] or "").split(",")
                    options = [item.strip() for item in options if item.strip()]
                    if self.convergence != "default":
                        options = [i for i in options if i.lower() not in {"loose", "tight", "verytight"}]
                        options.append(self.convergence)
                    if self.max_cycles is not None:
                        options = [i for i in options if not re.fullmatch(r"MaxCycles?\s*=\s*\d+", i, re.I)]
                        options.append(f"MaxCycles={self.max_cycles}")
                    return "Opt=(" + ",".join(options) + ")"
                if re.search(r"(?<!\S)opt\b", keywords, re.I) and not OPT.search(keywords):
                    raise ValidationError("Unsupported Gaussian Opt syntax: review the template")
                keywords = OPT.sub(optimize, keywords)
            prefix = part[:route.start()]
            for key, aliases, value in (
                ("mem", "mem", f"{self.memory_mb}MB" if self.memory_mb else None),
                ("nprocshared", "nproc(?:shared)?", self.cores),
            ):
                if value is None:
                    continue
                pattern = re.compile(rf"^%{aliases}[ \t]*=[^\n]*$", re.I | re.M)
                setting = f"%{key}={value}"
                prefix = pattern.sub(setting, prefix) if pattern.search(prefix) else prefix + setting + "\n"
            return prefix + keywords + part[route.end():]
        return "--Link1--".join(section(part) for part in LINK.split(deck))


def check_electrons(elements, charge, multiplicity):
    if not elements or any(element not in ELEMENTS[1:] for element in elements):
        raise ValidationError("Gaussian requires unambiguous explicit elements for every atom")
    electrons = sum(ELEMENTS.index(element) for element in elements) - charge
    if multiplicity < 1 or electrons < multiplicity - 1 or (electrons - multiplicity + 1) % 2:
        raise ValidationError(f"Gaussian electron count {electrons} is incompatible with multiplicity {multiplicity}")


def gaussian_program(configured, environment):
    optional = environment.get("optional_tools", {})
    command = str(configured or optional.get("g16") or optional.get("g09") or "").strip()
    path = Path(shutil.which(command) or command).expanduser()
    if not command or not path.is_file() or path.name.lower() in {"g16w.exe", "g09w.exe"}:
        raise DependencyError("Select the Gaussian command-line executable (g16.exe on Windows)")
    return path.resolve()


def run_gaussian(runner, executable, input_path, *, timeout=86400, scratch=None):
    """Use the Windows positional file adapter or Unix Gaussian stdin/stdout."""
    deck = input_path.resolve()
    log = deck.with_suffix(".log")
    if log.exists():
        raise ValidationError(f"Gaussian output already exists in this attempt: {log}")
    if scratch is None:
        scratch = deck.parent / ("scratch_" + deck.stem)
        scratch.mkdir(exist_ok=False)
    program = Path(executable).resolve()
    env = {"GAUSS_SCRDIR": str(scratch)}
    windows_cli = os.name == "nt" and program.suffix.lower() == ".exe"
    command = [str(program)]
    stdin = None
    if windows_cli:
        command.extend([str(deck), str(log), f"/exedir={program.parent}", f"/scrdir={scratch}"])
        env.update(GAUSS_EXEDIR=str(program.parent), PATH=str(program.parent) + os.pathsep + os.environ.get("PATH", ""))
    else:
        stdin = deck.read_text(encoding="ascii")
    result = runner.run(command, cwd=deck.parent, stdin=stdin, env=env,
                        required_inputs=[deck], timeout=timeout, allow_failure=True)
    if not windows_cli:
        log.write_text(result.stdout, encoding="utf-8")
    if windows_cli and (result.returncode & 0xFFFFFFFF) == 0xC0000005:
        raise ValidationError(
            f"Gaussian {deck.name} crashed with Windows access violation (0xC0000005). "
            f"Job files retained in {deck.parent}."
        )
    if result.returncode != 0:
        raise ValidationError(f"Gaussian {deck.name} exited {result.returncode}; inspect {deck.parent}")
    if not log.is_file():
        raise ValidationError(f"Gaussian {deck.name} exited successfully without creating {log}")
    return command


def validate_gaussian_log(deck, output, inherited_state=None, provenance=None):
    """Validate each Link1 job against its requested electronic state and task."""
    links = LINK.split(deck)
    ends = list(NORMAL.finditer(output))
    if len(ends) != len(links) or re.search(r"Error termination|Convergence failure|Optimization stopped", output, re.I):
        raise ValidationError("Gaussian job did not reach normal termination for every link")
    if output[ends[-1].end():].strip():
        raise ValidationError("Gaussian output continues beyond its last normal termination")
    offset = 0
    state = inherited_state
    for part, end in zip(links, ends):
        segment = output[offset:end.start()]
        offset = end.end()
        route = ROUTE.search(part)
        if not route:
            raise ValidationError("Gaussian input route is missing")
        charge = CHARGE.search(part[route.end():])
        if charge:
            state = (int(charge[1]), int(charge[2]))
        observed = [(int(a), int(b)) for a, b in STATE.findall(segment)]
        if state is None or not observed or any(item != state for item in observed):
            raise ValidationError(f"Gaussian charge/multiplicity mismatch, expected {state}, found {observed}")
        if OPT.search(route[0]) and not re.search(r"^\s*Optimization completed\b", segment, re.M | re.I):
            raise ValidationError("Gaussian geometry optimization did not converge")
        if provenance and provenance not in segment:
            raise ValidationError("Gaussian output does not identify the exported job")
    return state


def optimized_xyz(output: str, expected: list[str]) -> str:
    headings = list(re.finditer(r"^\s*(?:Standard|Input|Z-Matrix) orientation:\s*$", output, re.I | re.M))
    if not headings:
        raise ValidationError("Gaussian final geometry is missing")
    lines = output[headings[-1].end():].splitlines()
    separators = [i for i, line in enumerate(lines) if re.fullmatch(r"\s*-{5,}\s*", line)]
    if len(separators) < 3:
        raise ValidationError("Truncated Gaussian orientation table")
    coordinates = []
    for index, raw in enumerate(lines[separators[1] + 1:separators[2]]):
        fields = raw.split()
        try:
            if (int(fields[0]) != index + 1 or int(fields[1]) != ELEMENTS.index(expected[index])
                    or len(fields) != 6 or not all(math.isfinite(float(v)) for v in fields[3:])):
                raise ValueError()
        except (IndexError, ValueError) as exc:
            raise ValidationError("Gaussian final geometry atom identities/coordinates differ from input") from exc
        coordinates.append(f"{expected[index]} {' '.join(fields[3:])}")
    if len(coordinates) != len(expected):
        raise ValidationError("Gaussian final geometry atom count differs from input")
    return f"{len(expected)}\nGaussian optimized coordinates (angstrom)\n" + "\n".join(coordinates) + "\n"
