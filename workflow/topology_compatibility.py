"""Conservative checks for fully preprocessed GROMACS topology text.

Unexpanded directives require preprocessing; this is not a full force-field
compatibility validator and is not yet a production grompp gate.
"""
from pathlib import Path
import re


def validate_topology_integration(path: Path) -> list[str]:
    text = Path(path).read_text(encoding="utf-8")
    lines = [line.partition(";")[0].strip() for line in text.splitlines()]
    if any(line.startswith("#") and not re.match(r"#\s*(?:line\b|\d)", line)
           for line in lines):
        return ["TOPOLOGY_PREPROCESSING_REQUIRED"]
    count = sum(bool(re.fullmatch(r"\[\s*defaults\s*\]", line, re.I)) for line in lines)
    return [] if count == 1 else ["TOPOLOGY_DEFAULTS_CONFLICT"]
