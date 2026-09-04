"""Conservative, auditable repair of common PDB atom-record problems.

The repair operates only on a project-owned copy.  It never changes residue
identity, chain, coordinates, element accounting, or the user's source file.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

from .errors import ValidationError


# PDB element fields are case-insensitive, but the set is deliberately
# explicit: an empty/unknown element must not be silently guessed.
_ELEMENTS = {
    "H", "HE", "LI", "BE", "B", "C", "N", "O", "F", "NE", "NA", "MG",
    "AL", "SI", "P", "S", "CL", "AR", "K", "CA", "SC", "TI", "V", "CR",
    "MN", "FE", "CO", "NI", "CU", "ZN", "GA", "GE", "AS", "SE", "BR",
    "KR", "RB", "SR", "Y", "ZR", "NB", "MO", "TC", "RU", "RH", "PD",
    "AG", "CD", "IN", "SN", "SB", "TE", "I", "XE", "CS", "BA", "LA",
    "CE", "PR", "ND", "PM", "SM", "EU", "GD", "TB", "DY", "HO", "ER",
    "TM", "YB", "LU", "HF", "TA", "W", "RE", "OS", "IR", "PT", "AU",
    "HG", "TL", "PB", "BI", "PO", "AT", "RN", "FR", "RA", "AC", "TH",
    "PA", "U", "NP", "PU", "AM", "CM", "BK", "CF", "ES", "FM", "MD",
    "NO", "LR", "RF", "DB", "SG", "BH", "HS", "MT", "DS", "RG", "CN",
    "NH", "FL", "MC", "LV", "TS", "OG",
}
_VALID_NAME = re.compile(r"^[A-Za-z0-9*'\\-]{1,4}$")


@dataclass(frozen=True)
class RepairAction:
    """One deterministic change made to a project-owned PDB copy."""

    action: str
    line: int
    identity: str
    original_name: str = ""
    new_name: str = ""
    element: str = ""
    detail: str = ""

    def as_dict(self) -> dict[str, str | int]:
        return asdict(self)


@dataclass(frozen=True)
class StructureRepairResult:
    path: Path
    changed: bool
    report_json: Path
    report_txt: Path
    actions: tuple[RepairAction, ...]


@dataclass
class _Record:
    line_index: int
    raw: str
    record: str
    serial: int
    name: str
    altloc: str
    resname: str
    chain: str
    resid: str
    x: float
    y: float
    z: float
    occupancy: float
    element: str
    source_name: str = ""
    keep: bool = True
    replacement_serial: int | None = None

    @property
    def base_key(self) -> tuple[str, str, str, str]:
        return self.chain, self.resid, self.resname, self.name

    @property
    def key(self) -> tuple[str, str, str, str, str]:
        return (*self.base_key, self.altloc)

    @property
    def identity(self) -> str:
        return f"{self.chain}/{self.resid}/{self.resname}/{self.name}/{self.altloc}"


def _parse_float(raw: str, default: float = 0.0) -> float:
    try:
        return float(raw.strip()) if raw.strip() else default
    except ValueError as exc:
        raise ValidationError(f"Invalid numeric PDB field: {raw!r}") from exc


def _element_from_line(padded: str, name: str, line_number: int) -> str:
    explicit = padded[76:78].strip().upper()
    if explicit:
        if explicit not in _ELEMENTS:
            raise ValidationError(f"Unknown element {explicit!r} on PDB atom line {line_number}")
        return explicit
    # A blank element field is common in hand-written PDBs.  Permit only a
    # deterministic one/two-letter inference from the atom name; punctuation
    # or an unrecognised token is an unsafe case and must be reviewed.
    token = re.sub(r"^[0-9]+", "", name.strip()).upper()
    inferred = ""
    if len(token) >= 2 and token[:2] in _ELEMENTS:
        inferred = token[:2]
    elif token[:1] in _ELEMENTS:
        inferred = token[:1]
    if not inferred:
        raise ValidationError(
            f"Unknown element on PDB atom line {line_number}; element field is empty for atom {name!r}"
        )
    return inferred


def _parse_records(lines: list[str]) -> tuple[list[str], list[_Record]]:
    model_count = sum(1 for line in lines if line[0:6].strip().upper() == "MODEL")
    if model_count > 1:
        raise ValidationError(
            f"PDB contains {model_count} MODEL records; extract one model before automatic repair"
        )
    output = list(lines)
    records: list[_Record] = []
    for index, line in enumerate(lines):
        record = line[0:6].strip().upper()
        if record not in {"ATOM", "HETATM"}:
            continue
        padded = line.ljust(80)
        try:
            source_name = padded[12:16].strip()
            serial = int(padded[6:11].strip() or len(records) + 1)
            resname = padded[17:20].strip().upper()
            chain = padded[21:22].strip() or "_"
            resid = (padded[22:26].strip() + padded[26:27].strip()) or "0"
            occupancy = _parse_float(padded[54:60], 0.0)
            element = _element_from_line(padded, source_name, index + 1)
            if source_name and _VALID_NAME.fullmatch(source_name):
                name = source_name
            else:
                # Preserve the element while assigning a deterministic,
                # PDB-compatible fallback.  The original token is retained
                # in ``source_name`` and recorded in the audit report.
                name = (element[:1] + str(serial))[:4]
            records.append(_Record(
                line_index=index, raw=line, record=record, serial=serial,
                name=name, altloc=padded[16:17].strip(), resname=resname,
                chain=chain, resid=resid,
                x=_parse_float(padded[30:38]), y=_parse_float(padded[38:46]),
                z=_parse_float(padded[46:54]), occupancy=occupancy,
                element=element, source_name=source_name,
            ))
        except ValueError as exc:
            raise ValidationError(f"Cannot parse PDB atom line {index + 1}: {line}") from exc
    # A few callers (and some legacy conversion probes) hand the repair stage
    # a placeholder PDB containing only END/remarks.  There is nothing safe to
    # rewrite in that case, so preserve it byte-for-byte and let the normal
    # component/structure validation report the more useful "no atoms"
    # diagnostic later in the pipeline.  Real structures still reach the
    # coordinate/name checks above and unknown elements remain a hard error.
    return output, records


def _altloc_rank(record: _Record) -> tuple[float, int, str]:
    # Highest occupancy wins.  Ties are deterministic: blank, A, then the
    # remaining labels in lexical order.
    label = record.altloc.upper()
    priority = 0 if not label else 1 if label == "A" else 2
    return record.occupancy, -priority, label


def _identity_text(record: _Record, *, name: str | None = None) -> str:
    atom_name = record.name if name is None else name
    return f"{record.chain}/{record.resid}/{record.resname}/{atom_name}/{record.altloc}"


def _resolve_altlocs_and_exact_duplicates(
    records: list[_Record], actions: list[RepairAction],
) -> tuple[list[_Record], dict[int, int]]:
    by_base: dict[tuple[str, str, str, str], list[_Record]] = {}
    for record in records:
        by_base.setdefault(record.base_key, []).append(record)
    for group in by_base.values():
        labels = {record.altloc for record in group}
        if len(labels) > 1:
            chosen = max(group, key=_altloc_rank)
            for record in group:
                if record is chosen:
                    continue
                record.keep = False
                record.replacement_serial = chosen.serial
                actions.append(RepairAction(
                    action="altloc_selected", line=record.line_index + 1,
                    identity=record.identity, original_name=record.name,
                    element=record.element,
                    detail=f"kept altLoc {chosen.altloc or 'blank'} with occupancy {chosen.occupancy:g}",
                ))
            chosen.altloc = ""
        # After altLoc resolution, exact repeated coordinates are redundant.
        seen: list[_Record] = []
        for record in group:
            if not record.keep:
                continue
            duplicate = next((other for other in seen if (
                record.name == other.name and record.element == other.element
                and record.x == other.x and record.y == other.y and record.z == other.z
            )), None)
            if duplicate is not None:
                record.keep = False
                record.replacement_serial = duplicate.serial
                actions.append(RepairAction(
                    action="removed_exact_duplicate", line=record.line_index + 1,
                    identity=record.identity, original_name=record.name,
                    element=record.element, detail=f"same coordinates as line {duplicate.line_index + 1}",
                ))
            else:
                seen.append(record)
    serial_map = {
        record.serial: record.replacement_serial
        for record in records
        if not record.keep and record.replacement_serial is not None
    }
    return [record for record in records if record.keep], serial_map


def _suffix(index: int) -> str:
    # A, B, ... Z, then 1, 2, ...; all names remain at most four characters.
    if index < 26:
        return chr(ord("A") + index)
    return str(index - 25)


def _unique_name(base: str, element: str, ordinal: int, occupied: set[str]) -> str:
    suffix = _suffix(ordinal)
    stem = base[: max(1, 4 - len(suffix))]
    candidate = (stem + suffix)[:4]
    if candidate.upper() not in occupied:
        return candidate
    for attempt in range(1, 1000):
        suffix = _suffix(ordinal + attempt)
        candidate = ((base[: max(1, 4 - len(suffix))] or element[:1]) + suffix)[:4]
        if candidate.upper() not in occupied:
            return candidate
    raise ValidationError(f"Unable to generate a unique PDB atom name for {base!r}")


def _normalize_and_uniquify_names(records: list[_Record], actions: list[RepairAction]) -> None:
    for record in records:
        if record.source_name != record.name:
            original = record.source_name or "<blank>"
            actions.append(RepairAction(
                action="normalized_name", line=record.line_index + 1,
                identity=f"{record.chain}/{record.resid}/{record.resname}/{original}/{record.altloc}",
                original_name=record.source_name, new_name=record.name,
                element=record.element,
                detail="blank or invalid atom name normalized to a PDB-compatible token",
            ))
    by_base: dict[tuple[str, str, str, str], list[_Record]] = {}
    for record in records:
        by_base.setdefault(record.base_key, []).append(record)
    by_residue: dict[tuple[str, str, str], list[_Record]] = {}
    for record in records:
        by_residue.setdefault((record.chain, record.resid, record.resname), []).append(record)
    for key, group in by_base.items():
        if len(group) < 2:
            continue
        _chain, _resid, _resname, original_name = key
        occupied = {
            item.name.upper() for item in by_residue[(key[0], key[1], key[2])]
            if item not in group
        }
        occupied.update({record.name.upper() for record in records if record not in group})
        for ordinal, record in enumerate(group):
            new_name = _unique_name(original_name, record.element, ordinal, occupied)
            occupied.add(new_name.upper())
            old_name = record.name
            record.name = new_name
            actions.append(RepairAction(
                action="renamed_duplicate", line=record.line_index + 1,
                identity=_identity_text(record, name=old_name), original_name=old_name,
                new_name=new_name, element=record.element,
                detail="coordinate-distinct records shared one atom identifier",
            ))


def _render_name(raw: str, name: str) -> str:
    padded = raw.ljust(80)
    # Kept alternate-location records are canonicalized to the blank label.
    return padded[:12] + name.rjust(4) + " " + padded[17:].rstrip()


def _render_conect(raw: str, serial_map: dict[int, int]) -> str:
    """Preserve connectivity when an exact/altLoc duplicate is discarded."""
    padded = raw.ljust(6)
    try:
        serials = [
            int(raw[position:position + 5])
            for position in range(6, len(raw), 5)
            if raw[position:position + 5].strip()
        ]
    except ValueError:
        return raw.rstrip()
    mapped: list[int] = []
    for serial in serials:
        seen: set[int] = set()
        while serial in serial_map and serial not in seen:
            seen.add(serial)
            serial = serial_map[serial]
        if serial not in mapped:
            mapped.append(serial)
    if len(mapped) < 2:
        return ""
    return padded[:6] + "".join(f"{serial:5d}" for serial in mapped).rstrip()


def _write_reports(
    source: Path, destination: Path, report_dir: Path, actions: Iterable[RepairAction],
) -> tuple[Path, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    actions_list = list(actions)
    payload = {
        "schema_version": 1,
        "source": str(Path(source).resolve()),
        "destination": str(Path(destination).resolve()),
        "changed": bool(actions_list),
        "actions": [action.as_dict() for action in actions_list],
        "summary": {
            "renamed_duplicate_atoms": sum(a.action == "renamed_duplicate" for a in actions_list),
            "removed_exact_duplicates": sum(a.action == "removed_exact_duplicate" for a in actions_list),
            "altloc_selections": sum(a.action == "altloc_selected" for a in actions_list),
        },
    }
    report_json = report_dir / "structure_repair.json"
    report_txt = report_dir / "structure_repair.txt"
    report_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    lines = [
        "# AutoGMX structure repair report", "",
        f"Source: `{Path(source).resolve()}`",
        f"Repaired copy: `{Path(destination).resolve()}`",
        f"Changed: {'yes' if actions_list else 'no'}", "",
    ]
    if not actions_list:
        lines.append("No automatic repair was necessary.")
    else:
        lines.append("Actions:")
        for action in actions_list:
            mapping = f" {action.original_name} -> {action.new_name}" if action.new_name else ""
            lines.append(
                f"- line {action.line}: `{action.identity}`; {action.action}{mapping}; "
                f"element={action.element}; {action.detail}"
            )
    report_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_json, report_txt


def repair_pdb_structure(source: Path, destination: Path, report_dir: Path) -> StructureRepairResult:
    """Repair a PDB copy and emit JSON/text audit reports."""
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    if not source.is_file():
        raise ValidationError(f"Structure file not found: {source}")
    lines, records = _parse_records(source.read_text(encoding="utf-8", errors="replace").splitlines())
    actions: list[RepairAction] = []
    records, serial_map = _resolve_altlocs_and_exact_duplicates(records, actions)
    _normalize_and_uniquify_names(records, actions)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not actions:
        # A no-op repair must remain byte-identical so existing checkpoints and
        # structure recovery can safely adopt previously generated outputs.
        shutil.copy2(source, destination)
    else:
        by_line = {record.line_index: record for record in records}
        rendered = list(lines)
        for index, record in by_line.items():
            rendered[index] = _render_name(record.raw, record.name)
        for index, line in enumerate(lines):
            if index not in by_line and line[0:6].strip().upper() in {"ATOM", "HETATM"}:
                rendered[index] = ""
            elif line[0:6].strip().upper() == "CONECT" and serial_map:
                rendered[index] = _render_conect(line, serial_map)
        rendered = [line for line in rendered if line != ""]
        destination.write_text("\n".join(rendered) + "\n", encoding="utf-8")
    report_json, report_txt = _write_reports(source, destination, Path(report_dir), actions)
    return StructureRepairResult(
        path=destination, changed=bool(actions), report_json=report_json,
        report_txt=report_txt, actions=tuple(actions),
    )
