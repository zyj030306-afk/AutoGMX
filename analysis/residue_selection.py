"""Chain-safe protein-residue catalog and manual selection parsing.

The residue and atom indices in this module come directly from the TPR-backed
MDAnalysis universe.  They are therefore suitable for selecting atoms in an
AutoGMX processed VMD session, where the structure and trajectory retain the
TPR ``System`` atom order.  User expressions are parsed as plain data; they
are never converted into shell commands or executable VMD/Tcl snippets.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import math
from pathlib import Path
import re
from typing import Any, Iterable


MAX_SELECTED_RESIDUES = 50
MAX_EXPRESSION_LENGTH = 4096
MAX_EXPRESSION_TOKENS = 256
MAX_RESIDUE_NUMBER_DIGITS = 12


CHI_ATOMS: dict[str, tuple[tuple[str, str, str, str], ...]] = {
    "ARG": (
        ("N", "CA", "CB", "CG"),
        ("CA", "CB", "CG", "CD"),
        ("CB", "CG", "CD", "NE"),
        ("CG", "CD", "NE", "CZ"),
    ),
    "ASN": (("N", "CA", "CB", "CG"), ("CA", "CB", "CG", "OD1")),
    "ASP": (("N", "CA", "CB", "CG"), ("CA", "CB", "CG", "OD1")),
    "CYS": (("N", "CA", "CB", "SG"),),
    "GLN": (
        ("N", "CA", "CB", "CG"),
        ("CA", "CB", "CG", "CD"),
        ("CB", "CG", "CD", "OE1"),
    ),
    "GLU": (
        ("N", "CA", "CB", "CG"),
        ("CA", "CB", "CG", "CD"),
        ("CB", "CG", "CD", "OE1"),
    ),
    "HIS": (("N", "CA", "CB", "CG"), ("CA", "CB", "CG", "ND1")),
    "ILE": (("N", "CA", "CB", "CG1"), ("CA", "CB", "CG1", "CD1")),
    "LEU": (("N", "CA", "CB", "CG"), ("CA", "CB", "CG", "CD1")),
    "LYS": (
        ("N", "CA", "CB", "CG"),
        ("CA", "CB", "CG", "CD"),
        ("CB", "CG", "CD", "CE"),
        ("CG", "CD", "CE", "NZ"),
    ),
    "MET": (
        ("N", "CA", "CB", "CG"),
        ("CA", "CB", "CG", "SD"),
        ("CB", "CG", "SD", "CE"),
    ),
    "PHE": (("N", "CA", "CB", "CG"), ("CA", "CB", "CG", "CD1")),
    "PRO": (("N", "CA", "CB", "CG"), ("CA", "CB", "CG", "CD")),
    "SER": (("N", "CA", "CB", "OG"),),
    "THR": (("N", "CA", "CB", "OG1"),),
    "TRP": (("N", "CA", "CB", "CG"), ("CA", "CB", "CG", "CD1")),
    "TYR": (("N", "CA", "CB", "CG"), ("CA", "CB", "CG", "CD1")),
    "VAL": (("N", "CA", "CB", "CG1"),),
}


RESNAME_ALIASES: dict[str, str] = {
    "HID": "HIS",
    "HIE": "HIS",
    "HIP": "HIS",
    "HSD": "HIS",
    "HSE": "HIS",
    "HSP": "HIS",
    "CYM": "CYS",
    "CYX": "CYS",
    "ASH": "ASP",
    "GLH": "GLU",
    "LYN": "LYS",
}


@dataclass(frozen=True)
class DihedralDefinition:
    """One named dihedral expressed as four zero-based TPR atom indices."""

    name: str
    atom_indices: tuple[int, int, int, int]


@dataclass(frozen=True)
class ResidueCatalogEntry:
    """Immutable protein-residue record derived from the TPR topology."""

    key: str
    chain_label: str
    segid: str
    chain_id: str
    resid: int
    insertion_code: str
    resname: str
    residue_index: int
    atom_indices: tuple[int, ...]
    heavy_atom_indices: tuple[int, ...]
    atom_names: tuple[str, ...]
    atom_masses: tuple[float | None, ...]
    dihedrals: tuple[DihedralDefinition, ...]


@dataclass(frozen=True)
class ResidueCatalog:
    """All protein residues plus the full ``System`` topology atom count."""

    entries: tuple[ResidueCatalogEntry, ...]
    topology_atom_count: int
    chain_source: str
    warning: str | None = None


@dataclass(frozen=True)
class ResidueSelectionResolution:
    """Parsed entries and validation errors from a manual expression."""

    entries: tuple[ResidueCatalogEntry, ...]
    errors: tuple[str, ...]


@dataclass(frozen=True)
class _RawResidue:
    entry: ResidueCatalogEntry
    segment_identity: tuple[str, str]
    fragment_identity: int | None


_RESIDUE_TOKEN = re.compile(r"[ \t]*([0-9]+)(?:[ \t]*-[ \t]*([0-9]+))?[ \t]*")


def _display_residue(item: ResidueCatalogEntry) -> str:
    insertion = item.insertion_code.strip()
    return f"{item.chain_label}:{item.resid}{insertion}"


def _append_missing_range_errors(
    errors: list[str],
    *,
    chain: str,
    start: int,
    end: int,
    present_resids: set[int],
) -> None:
    """Report absent values without expanding an attacker-sized integer range."""

    missing_count = end - start + 1 - len(present_resids)
    if missing_count <= 0:
        return
    prefix = f"{chain}:" if chain else ""
    if end - start <= 200:
        for resid in range(start, end + 1):
            if resid not in present_resids:
                errors.append(f"未找到残基：{prefix}{resid}")
        return
    errors.append(
        f"残基范围 {prefix}{start}-{end} 中有 {missing_count} 个编号未在蛋白目录中找到。"
    )


def parse_residue_expression(
    expression: str,
    catalog: ResidueCatalog,
) -> ResidueSelectionResolution:
    """Parse a chain-aware residue expression as inert text.

    Grammar is deliberately ASCII and small: semicolons separate clauses,
    commas separate residue numbers/ranges, and an optional ``chain:`` prefix
    qualifies a clause.  Successfully understood entries remain available for
    GUI preview when another token is invalid, but callers must require an
    empty ``errors`` tuple before executing an action.
    """

    selected: dict[str, ResidueCatalogEntry] = {}
    errors: list[str] = []
    raw_text = str(expression)
    if len(raw_text) > MAX_EXPRESSION_LENGTH:
        return ResidueSelectionResolution(
            (),
            (
                f"选择表达式最多允许 {MAX_EXPRESSION_LENGTH} 个字符；"
                f"当前为 {len(raw_text)} 个。",
            ),
        )
    text = raw_text.strip()
    if not text:
        return ResidueSelectionResolution((), ())
    token_count = sum(len(clause.split(",")) for clause in text.split(";"))
    if token_count > MAX_EXPRESSION_TOKENS:
        return ResidueSelectionResolution(
            (),
            (
                f"选择表达式最多允许 {MAX_EXPRESSION_TOKENS} 个残基编号或范围；"
                f"当前为 {token_count} 个。",
            ),
        )

    chain_labels = {
        item.chain_label.casefold(): item.chain_label for item in catalog.entries
    }
    entries_by_resid: dict[int, list[ResidueCatalogEntry]] = defaultdict(list)
    entries_by_chain_resid: dict[tuple[str, int], list[ResidueCatalogEntry]] = (
        defaultdict(list)
    )
    resids_by_chain: dict[str, set[int]] = defaultdict(set)
    for item in catalog.entries:
        entries_by_resid[item.resid].append(item)
        chain_key = item.chain_label.casefold()
        entries_by_chain_resid[(chain_key, item.resid)].append(item)
        resids_by_chain[chain_key].add(item.resid)
    sorted_resids = tuple(sorted(entries_by_resid))
    sorted_resids_by_chain = {
        chain_key: tuple(sorted(resids))
        for chain_key, resids in resids_by_chain.items()
    }

    for clause in text.split(";"):
        clause = clause.strip()
        if not clause:
            errors.append("存在空的链选择段。")
            continue

        chain_text, separator, body = clause.partition(":")
        if separator:
            chain = chain_text.strip()
            body = body.strip()
            if not chain:
                errors.append("链标签不能为空。")
                continue
            if ":" in body:
                errors.append(f"无法识别残基范围：{body or '<空>'}")
                continue
            canonical_chain = chain_labels.get(chain.casefold())
            if canonical_chain is None:
                errors.append(f"未找到链：{chain}")
                continue
            chain_folded = canonical_chain.casefold()
        else:
            chain = ""
            chain_folded = ""
            body = chain_text.strip()

        for token in body.split(","):
            match = _RESIDUE_TOKEN.fullmatch(token)
            if match is None:
                errors.append(f"无法识别残基范围：{token.strip() or '<空>'}")
                continue
            start_text = match.group(1)
            end_text = match.group(2) or start_text
            if max(len(start_text), len(end_text)) > MAX_RESIDUE_NUMBER_DIGITS:
                errors.append(
                    f"残基编号过长；最多允许 {MAX_RESIDUE_NUMBER_DIGITS} 位 ASCII 数字。"
                )
                continue
            try:
                start = int(start_text)
                end = int(end_text)
            except (ValueError, OverflowError):
                errors.append("残基编号无法转换为受支持的整数。")
                continue
            if end < start:
                errors.append(f"残基范围起点大于终点：{token.strip()}")
                continue

            if chain:
                available_resids = sorted_resids_by_chain.get(chain_folded, ())
                lower = bisect_left(available_resids, start)
                upper = bisect_right(available_resids, end)
                candidates = {
                    resid: tuple(
                        sorted(
                            entries_by_chain_resid.get((chain_folded, resid), ()),
                            key=lambda item: item.residue_index,
                        )
                    )
                    for resid in available_resids[lower:upper]
                }
            else:
                lower = bisect_left(sorted_resids, start)
                upper = bisect_right(sorted_resids, end)
                candidates = {
                    resid: tuple(
                        sorted(
                            entries_by_resid.get(resid, ()),
                            key=lambda item: item.residue_index,
                        )
                    )
                    for resid in sorted_resids[lower:upper]
                }

            _append_missing_range_errors(
                errors,
                chain=chain,
                start=start,
                end=end,
                present_resids=set(candidates),
            )
            for resid, matches in candidates.items():
                if len(matches) == 1:
                    selected[matches[0].key] = matches[0]
                    continue
                choices = ", ".join(_display_residue(item) for item in matches)
                matched_chains = {
                    item.chain_label.casefold() for item in matches
                }
                insertion_codes = {
                    item.insertion_code.casefold() for item in matches
                }
                if len(matched_chains) == 1 and (
                    len(insertion_codes) > 1 or any(item.insertion_code for item in matches)
                ):
                    errors.append(
                        f"残基 {matches[0].chain_label}:{resid} 有多个插入码候选："
                        f"{choices}；当前数字语法不支持插入码，请改用残基目录表选择。"
                    )
                elif len(matched_chains) == 1:
                    errors.append(
                        f"残基 {matches[0].chain_label}:{resid} 对应多个拓扑记录："
                        f"{choices}；请改用残基目录表选择。"
                    )
                else:
                    errors.append(f"残基 {resid} 不唯一，必须指定链：{choices}")

    entries = tuple(sorted(selected.values(), key=lambda item: item.residue_index))
    if len(entries) > MAX_SELECTED_RESIDUES:
        errors.append(
            f"最多选择 {MAX_SELECTED_RESIDUES} 个残基；当前为 {len(entries)} 个。"
        )
    return ResidueSelectionResolution(entries, tuple(errors))


def _safe_tuple(value: Any, attribute: str) -> tuple[Any, ...]:
    try:
        result = getattr(value, attribute)
    except Exception:  # noqa: BLE001 - optional topology attributes vary by TPR
        return ()
    try:
        return tuple(result)
    except Exception:  # noqa: BLE001 - malformed optional data remains nonfatal
        return ()


def _safe_getattr(value: Any, attribute: str, default: Any = None) -> Any:
    try:
        return getattr(value, attribute)
    except Exception:  # noqa: BLE001 - MDAnalysis can raise NoDataError here
        return default


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _residue_segid(residue: Any) -> tuple[str, tuple[str, str]]:
    segid = _clean_text(_safe_getattr(residue, "segid", ""))
    segment = _safe_getattr(residue, "segment", None)
    if not segid and segment is not None:
        segid = _clean_text(_safe_getattr(segment, "segid", ""))
    if not segid:
        atom_segids = {
            _clean_text(value)
            for value in _safe_tuple(getattr(residue, "atoms", None), "segids")
            if _clean_text(value)
        }
        if len(atom_segids) == 1:
            segid = atom_segids.pop()
    segment_index = ""
    if segment is not None:
        for attribute in ("ix", "segindex"):
            try:
                segment_index = str(int(_safe_getattr(segment, attribute)))
                break
            except (AttributeError, TypeError, ValueError):
                continue
    # Include the text in the identity because minimal fake/readers can reuse
    # the same default numerical segment index for differently named segments.
    return segid, (segid, segment_index)


def _residue_chain_id(residue: Any) -> str:
    for attribute in ("chainID", "chain_id"):
        chain_id = _clean_text(_safe_getattr(residue, attribute, ""))
        if chain_id:
            return chain_id
    chain_ids = {
        _clean_text(value)
        for value in _safe_tuple(getattr(residue, "atoms", None), "chainIDs")
        if _clean_text(value)
    }
    if len(chain_ids) == 1:
        return chain_ids.pop()
    return ""


def _fragment_atom_map(protein: Any) -> dict[int, int]:
    try:
        fragments = tuple(protein.fragments)
    except Exception:  # noqa: BLE001 - bonds/fragments are optional in a TPR parser
        return {}

    indexed_fragments: list[tuple[int, tuple[int, ...]]] = []
    for fragment in fragments:
        indices = tuple(sorted(int(value) for value in _safe_tuple(fragment, "indices")))
        if indices:
            indexed_fragments.append((indices[0], indices))
    indexed_fragments.sort(key=lambda item: (item[0], item[1]))
    result: dict[int, int] = {}
    for ordinal, (_minimum, indices) in enumerate(indexed_fragments, start=1):
        for atom_index in indices:
            result[atom_index] = ordinal
    return result


def _protein_bond_pairs(protein: Any) -> frozenset[tuple[int, int]] | None:
    """Return normalized atom-index bonds, or ``None`` when bonds are unavailable."""

    try:
        bonds = protein.bonds
    except Exception:  # noqa: BLE001 - MDAnalysis raises NoDataError without bonds
        return None
    if bonds is None:
        return None

    rows: tuple[Any, ...] | None = None
    to_indices = _safe_getattr(bonds, "to_indices", None)
    if callable(to_indices):
        try:
            rows = tuple(to_indices())
        except Exception:  # noqa: BLE001 - fall back to iterating bond objects
            rows = None
    if rows is None:
        try:
            rows = tuple(bonds)
        except Exception:  # noqa: BLE001 - present but unreadable is conservative
            return frozenset()

    pairs: set[tuple[int, int]] = set()
    for bond in rows:
        indices = _safe_tuple(bond, "indices")
        if not indices:
            atoms = _safe_getattr(bond, "atoms", None)
            indices = _safe_tuple(atoms, "indices")
        if not indices:
            try:
                indices = tuple(bond)
            except Exception:  # noqa: BLE001 - ignore malformed individual bond
                continue
        if len(indices) != 2:
            continue
        try:
            first, second = (int(indices[0]), int(indices[1]))
        except (TypeError, ValueError, OverflowError):
            continue
        if first != second:
            pairs.add((first, second) if first < second else (second, first))
    return frozenset(pairs)


def _residue_fragment(
    atom_indices: tuple[int, ...], fragment_atom_map: dict[int, int]
) -> int | None:
    identities = {
        fragment_atom_map[index]
        for index in atom_indices
        if index in fragment_atom_map
    }
    if len(identities) == 1:
        return identities.pop()
    return None


def _atom_masses(atoms: Any, count: int) -> tuple[float | None, ...]:
    values = _safe_tuple(atoms, "masses")
    if len(values) != count:
        return (None,) * count
    masses: list[float | None] = []
    for value in values:
        try:
            mass = float(value)
        except (TypeError, ValueError):
            masses.append(None)
            continue
        masses.append(mass if math.isfinite(mass) and mass > 0.0 else None)
    return tuple(masses)


def _heavy_atom_indices(
    atoms: Any,
    atom_indices: tuple[int, ...],
    atom_names: tuple[str, ...],
) -> tuple[int, ...]:
    elements = tuple(_clean_text(value).upper() for value in _safe_tuple(atoms, "elements"))
    if len(elements) == len(atom_indices):
        return tuple(
            index
            for index, name, element in zip(atom_indices, atom_names, elements)
            if (element != "H" if element else not name.upper().startswith("H"))
        )
    return tuple(
        index
        for index, name in zip(atom_indices, atom_names)
        if not name.upper().startswith("H")
    )


def _extract_raw_residues(protein: Any) -> tuple[_RawResidue, ...]:
    fragment_atom_map = _fragment_atom_map(protein)
    raw: list[_RawResidue] = []
    for fallback_index, residue in enumerate(tuple(protein.residues)):
        try:
            residue_index = int(getattr(residue, "ix"))
        except (AttributeError, TypeError, ValueError):
            try:
                residue_index = int(getattr(residue, "resindex"))
            except (AttributeError, TypeError, ValueError):
                residue_index = fallback_index

        atoms = residue.atoms
        atom_indices = tuple(int(value) for value in _safe_tuple(atoms, "indices"))
        atom_names = tuple(_clean_text(value) for value in _safe_tuple(atoms, "names"))
        if len(atom_indices) != len(atom_names):
            raise ValueError(
                f"残基 residue:{residue_index} 的 atom index 与 atom name 数量不一致。"
            )
        segid, segment_identity = _residue_segid(residue)
        chain_id = _residue_chain_id(residue)
        insertion_code = _clean_text(_safe_getattr(residue, "icode", ""))
        if not insertion_code:
            insertion_code = _clean_text(
                _safe_getattr(residue, "insertion_code", "")
            )
        entry = ResidueCatalogEntry(
            key=f"residue:{residue_index}",
            chain_label="",
            segid=segid,
            chain_id=chain_id,
            resid=int(_safe_getattr(residue, "resid")),
            insertion_code=insertion_code,
            resname=_clean_text(_safe_getattr(residue, "resname", "")).upper(),
            residue_index=residue_index,
            atom_indices=atom_indices,
            heavy_atom_indices=_heavy_atom_indices(atoms, atom_indices, atom_names),
            atom_names=atom_names,
            atom_masses=_atom_masses(atoms, len(atom_indices)),
            dihedrals=(),
        )
        raw.append(
            _RawResidue(
                entry=entry,
                segment_identity=segment_identity,
                fragment_identity=_residue_fragment(atom_indices, fragment_atom_map),
            )
        )
    raw.sort(key=lambda item: item.entry.residue_index)
    residue_indices = [item.entry.residue_index for item in raw]
    if len(set(residue_indices)) != len(residue_indices):
        raise ValueError("TPR 中存在重复的 protein residue index，无法建立稳定选择键。")
    return tuple(raw)


def _choose_chain_source(raw: tuple[_RawResidue, ...]) -> str:
    if raw and all(item.entry.segid for item in raw):
        return "segid"
    if raw and all(item.entry.chain_id for item in raw):
        return "chain_id"
    return "fragment"


def _chain_groups(
    raw: tuple[_RawResidue, ...], chain_source: str
) -> tuple[dict[int, tuple[Any, ...]], dict[int, tuple[Any, ...]]]:
    """Return display groups and fragment-safe adjacency groups by residue index."""

    display_groups: dict[int, tuple[Any, ...]] = {}
    if chain_source == "segid":
        by_segment: dict[tuple[str, str], list[_RawResidue]] = defaultdict(list)
        for item in raw:
            by_segment[item.segment_identity].append(item)
        for segment_identity, members in by_segment.items():
            chain_ids = {item.entry.chain_id for item in members if item.entry.chain_id}
            fragments = {
                item.fragment_identity
                for item in members
                if item.fragment_identity is not None
            }
            split_by_chain = len(chain_ids) > 1 and all(
                item.entry.chain_id for item in members
            )
            split_by_fragment = (
                not split_by_chain
                and len(fragments) > 1
                and all(item.fragment_identity is not None for item in members)
            )
            for item in members:
                discriminator: tuple[Any, ...] = ()
                if split_by_chain:
                    discriminator = ("chain", item.entry.chain_id)
                elif split_by_fragment:
                    discriminator = ("fragment", item.fragment_identity)
                display_groups[item.entry.residue_index] = (
                    "segid",
                    segment_identity,
                    *discriminator,
                )
    elif chain_source == "chain_id":
        by_chain: dict[str, list[_RawResidue]] = defaultdict(list)
        for item in raw:
            by_chain[item.entry.chain_id].append(item)
        for chain_id, members in by_chain.items():
            fragments = {
                item.fragment_identity
                for item in members
                if item.fragment_identity is not None
            }
            split_by_fragment = len(fragments) > 1 and all(
                item.fragment_identity is not None for item in members
            )
            for item in members:
                suffix: tuple[Any, ...] = ()
                if split_by_fragment:
                    suffix = ("fragment", item.fragment_identity)
                display_groups[item.entry.residue_index] = (
                    "chain_id",
                    chain_id,
                    *suffix,
                )
    else:
        for item in raw:
            fragment = item.fragment_identity
            if fragment is None:
                fragment = 1
            display_groups[item.entry.residue_index] = ("fragment", fragment)

    adjacency_groups: dict[int, tuple[Any, ...]] = {}
    for item in raw:
        residue_index = item.entry.residue_index
        display_group = display_groups[residue_index]
        if item.fragment_identity is None:
            adjacency_groups[residue_index] = display_group
        else:
            adjacency_groups[residue_index] = (
                *display_group,
                "peptide_fragment",
                item.fragment_identity,
            )
    return display_groups, adjacency_groups


def _assign_chain_labels(
    raw: tuple[_RawResidue, ...],
    chain_source: str,
    display_groups: dict[int, tuple[Any, ...]],
) -> tuple[_RawResidue, ...]:
    ordered_groups: list[tuple[Any, ...]] = []
    group_base: dict[tuple[Any, ...], str] = {}
    for item in raw:
        group = display_groups[item.entry.residue_index]
        if group in group_base:
            continue
        ordered_groups.append(group)
        if chain_source == "segid":
            group_base[group] = item.entry.segid
        elif chain_source == "chain_id":
            group_base[group] = item.entry.chain_id
        else:
            group_base[group] = "Protein"

    if chain_source == "fragment":
        labels = {
            group: f"Protein-{ordinal}"
            for ordinal, group in enumerate(ordered_groups, start=1)
        }
    else:
        counts = Counter(base.casefold() for base in group_base.values())
        seen: Counter[str] = Counter()
        labels: dict[tuple[Any, ...], str] = {}
        used_labels: set[str] = set()
        for group in ordered_groups:
            base = group_base[group]
            folded = base.casefold()
            seen[folded] += 1
            candidate = base if counts[folded] == 1 else f"{base}-{seen[folded]}"
            suffix = seen[folded]
            while candidate.casefold() in used_labels:
                suffix += 1
                candidate = f"{base}-{suffix}"
            labels[group] = candidate
            used_labels.add(candidate.casefold())

    return tuple(
        replace(
            item,
            entry=replace(
                item.entry,
                chain_label=labels[display_groups[item.entry.residue_index]],
            ),
        )
        for item in raw
    )


def _name_map(entry: ResidueCatalogEntry) -> dict[str, tuple[int, ...]]:
    mapping: dict[str, list[int]] = defaultdict(list)
    for name, atom_index in zip(entry.atom_names, entry.atom_indices):
        mapping[name.upper()].append(atom_index)
    return {name: tuple(indices) for name, indices in mapping.items()}


def _exact_named_atoms(
    mappings_and_names: Iterable[tuple[dict[str, tuple[int, ...]], str]],
) -> tuple[int, ...] | None:
    indices: list[int] = []
    for mapping, name in mappings_and_names:
        matches = mapping.get(name, ())
        if len(matches) != 1:
            return None
        indices.append(matches[0])
    return tuple(indices)


def _has_named_bond(
    bond_pairs: frozenset[tuple[int, int]],
    first_names: dict[str, tuple[int, ...]],
    first_atom: str,
    second_names: dict[str, tuple[int, ...]],
    second_atom: str,
) -> bool:
    indices = _exact_named_atoms(
        ((first_names, first_atom), (second_names, second_atom))
    )
    if indices is None:
        return False
    first, second = indices
    pair = (first, second) if first < second else (second, first)
    return pair in bond_pairs


def _add_dihedrals(
    raw: tuple[_RawResidue, ...],
    adjacency_groups: dict[int, tuple[Any, ...]],
    bond_pairs: frozenset[tuple[int, int]] | None,
) -> tuple[ResidueCatalogEntry, ...]:
    by_group: dict[tuple[Any, ...], list[_RawResidue]] = defaultdict(list)
    for item in raw:
        by_group[adjacency_groups[item.entry.residue_index]].append(item)
    neighbors: dict[int, tuple[_RawResidue | None, _RawResidue | None]] = {}
    for members in by_group.values():
        members.sort(key=lambda item: item.entry.residue_index)
        for position, item in enumerate(members):
            previous = members[position - 1] if position else None
            following = members[position + 1] if position + 1 < len(members) else None
            if bond_pairs is None:
                if (
                    previous is not None
                    and previous.entry.residue_index + 1 != item.entry.residue_index
                ):
                    previous = None
                if (
                    following is not None
                    and item.entry.residue_index + 1
                    != following.entry.residue_index
                ):
                    following = None
            neighbors[item.entry.residue_index] = (previous, following)

    name_maps = {item.entry.residue_index: _name_map(item.entry) for item in raw}
    entries: list[ResidueCatalogEntry] = []
    for item in raw:
        current = item.entry
        current_names = name_maps[current.residue_index]
        previous, following = neighbors[current.residue_index]
        definitions: list[DihedralDefinition] = []
        phi_connected = previous is not None and (
            bond_pairs is None
            or _has_named_bond(
                bond_pairs,
                name_maps[previous.entry.residue_index],
                "C",
                current_names,
                "N",
            )
        )
        if previous is not None and phi_connected:
            atom_indices = _exact_named_atoms(
                (
                    (name_maps[previous.entry.residue_index], "C"),
                    (current_names, "N"),
                    (current_names, "CA"),
                    (current_names, "C"),
                )
            )
            if atom_indices is not None:
                definitions.append(
                    DihedralDefinition("phi", tuple(atom_indices))  # type: ignore[arg-type]
                )
        psi_connected = following is not None and (
            bond_pairs is None
            or _has_named_bond(
                bond_pairs,
                current_names,
                "C",
                name_maps[following.entry.residue_index],
                "N",
            )
        )
        if following is not None and psi_connected:
            atom_indices = _exact_named_atoms(
                (
                    (current_names, "N"),
                    (current_names, "CA"),
                    (current_names, "C"),
                    (name_maps[following.entry.residue_index], "N"),
                )
            )
            if atom_indices is not None:
                definitions.append(
                    DihedralDefinition("psi", tuple(atom_indices))  # type: ignore[arg-type]
                )

        canonical_resname = RESNAME_ALIASES.get(current.resname, current.resname)
        for number, atom_names in enumerate(CHI_ATOMS.get(canonical_resname, ()), start=1):
            atom_indices = _exact_named_atoms(
                (current_names, atom_name) for atom_name in atom_names
            )
            if atom_indices is not None:
                definitions.append(
                    DihedralDefinition(
                        f"chi{number}", tuple(atom_indices)  # type: ignore[arg-type]
                    )
                )
        entries.append(replace(current, dihedrals=tuple(definitions)))
    return tuple(entries)


def _catalog_failure(atom_count: int, exc: BaseException) -> ResidueCatalog:
    detail = _clean_text(exc) or exc.__class__.__name__
    return ResidueCatalog(
        entries=(),
        topology_atom_count=max(0, int(atom_count)),
        chain_source="unavailable",
        warning=f"无法从 TPR 建立蛋白残基目录：{detail}",
    )


def build_residue_catalog(topology: Path) -> ResidueCatalog:
    """Build a nonfatal, chain-safe protein residue catalog from a TPR file.

    Failure to import MDAnalysis, parse the topology, or select protein atoms
    returns an empty catalog with a warning.  Ordinary AutoGMX analysis can
    therefore continue even when this optional focus feature is unavailable.
    """

    topology_atom_count = 0
    try:
        import MDAnalysis as mda

        universe = mda.Universe(
            str(Path(topology).expanduser().resolve()),
            topology_format="TPR",
        )
    except Exception as exc:  # noqa: BLE001 - optional feature must be nonfatal
        return _catalog_failure(topology_atom_count, exc)

    try:
        topology_atom_count = len(universe.atoms)
        protein = universe.select_atoms("protein")
        if len(protein) == 0:
            return ResidueCatalog(
                entries=(),
                topology_atom_count=topology_atom_count,
                chain_source="none",
                warning="TPR 中未检测到蛋白残基。",
            )
        bond_pairs = _protein_bond_pairs(protein)
        raw = _extract_raw_residues(protein)
        if not raw:
            return ResidueCatalog(
                entries=(),
                topology_atom_count=topology_atom_count,
                chain_source="none",
                warning="TPR 中未检测到蛋白残基。",
            )
        chain_source = _choose_chain_source(raw)
        display_groups, adjacency_groups = _chain_groups(raw, chain_source)
        labeled = _assign_chain_labels(raw, chain_source, display_groups)
        entries = _add_dihedrals(labeled, adjacency_groups, bond_pairs)
        warning = None
        if chain_source == "fragment" and not any(
            item.fragment_identity is not None for item in raw
        ):
            warning = (
                "TPR 未提供 segment、chain ID 或可用连接片段；"
                "蛋白残基暂归入 Protein-1。"
            )
        return ResidueCatalog(
            entries=entries,
            topology_atom_count=topology_atom_count,
            chain_source=chain_source,
            warning=warning,
        )
    except Exception as exc:  # noqa: BLE001 - catalog is advisory/nonfatal
        return _catalog_failure(topology_atom_count, exc)


__all__ = [
    "CHI_ATOMS",
    "MAX_EXPRESSION_LENGTH",
    "MAX_EXPRESSION_TOKENS",
    "MAX_RESIDUE_NUMBER_DIGITS",
    "MAX_SELECTED_RESIDUES",
    "RESNAME_ALIASES",
    "DihedralDefinition",
    "ResidueCatalog",
    "ResidueCatalogEntry",
    "ResidueSelectionResolution",
    "build_residue_catalog",
    "parse_residue_expression",
]
