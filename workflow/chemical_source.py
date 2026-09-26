"""Raw chemical source records are provenance, never selected chemistry truth."""
from __future__ import annotations
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

@dataclass(frozen=True)
class SourceChemicalRecord:
    source_type: str
    source_path: str | None = None
    source_hash: str | None = None
    pdb_component: str | None = None
    ccd_id: str | None = None
    supplied_smiles: str | None = None
    supplied_sdf: str | None = None
    supplied_mol2: str | None = None
    raw_coordinates: tuple[tuple[float, float, float], ...] | None = None
    provenance: dict[str, Any] | None = None
    @classmethod
    def from_path(cls, source_type: str, path: Path, **kwargs):
        return cls(source_type, str(path), hashlib.sha256(path.read_bytes()).hexdigest(), **kwargs)
