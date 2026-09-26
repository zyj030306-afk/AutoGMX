"""Reverse-search selected ligand structures against the RCSB CCD.

The selected coordinates are first converted locally to canonical SMILES and
an InChIKey.  This module sends only those descriptors to the public RCSB APIs;
coordinate files are never uploaded.  An InChIKey hit can establish an exact
descriptor match.  RCSB graph-search hits remain candidates because the API's
graph modes may also return substructure matches.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .errors import ValidationError, WorkflowError
from . import __version__


SEARCH_URL = "https://search.rcsb.org/rcsbsearch/v2/query"
DATA_URL = "https://data.rcsb.org/rest/v1/core/chemcomp/{code}"
ALLOWED_HOSTS = frozenset({"search.rcsb.org", "data.rcsb.org"})
DEFAULT_TIMEOUT_SECONDS = 20.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
CACHE_TTL_SECONDS = 7 * 24 * 60 * 60
FAILURE_CACHE_TTL_SECONDS = 10 * 60
MAX_CANDIDATES = 10
_CODE_RE = re.compile(r"^[A-Z0-9]{1,5}$")
_INCHIKEY_RE = re.compile(r"^[A-Z]{14}-[A-Z]{10}-[A-Z]$")
_USER_AGENT = f"AutoGMX/{__version__} RCSB-reverse-search-read-only"

Transport = Callable[[str, bytes | None, float], bytes]


class RcsbReverseSearchError(WorkflowError):
    """Raised for invalid or unsafe RCSB reverse-search responses."""


@dataclass(frozen=True)
class ChemicalComponentMetadata:
    """Human-readable metadata for one CCD candidate."""

    code: str
    name: str | None
    formula: str | None
    formula_weight: float | None
    component_type: str | None
    inchikey: str | None
    canonical_smiles: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "formula": self.formula,
            "formula_weight": self.formula_weight,
            "component_type": self.component_type,
            "inchikey": self.inchikey,
            "canonical_smiles": self.canonical_smiles,
        }


@dataclass(frozen=True)
class RcsbReverseCandidate:
    """One RCSB molecular-definition hit and its confidence boundary."""

    code: str
    match_method: str
    descriptor_confirmed: bool
    score: float | None
    metadata: ChemicalComponentMetadata | None
    heavy_element_match: bool | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "match_method": self.match_method,
            "descriptor_confirmed": self.descriptor_confirmed,
            "score": self.score,
            "metadata": self.metadata.as_dict() if self.metadata else None,
            "heavy_element_match": self.heavy_element_match,
        }


@dataclass(frozen=True)
class RcsbReverseSearchResult:
    """Auditable result of an exact-then-candidate CCD reverse search."""

    canonical_smiles: str
    inchikey: str | None
    status: str
    candidates: tuple[RcsbReverseCandidate, ...]
    warnings: tuple[str, ...]
    queried_at_utc: str
    from_cache: bool
    cache_path: Path
    expected_heavy_elements: dict[str, int] | None = None

    @property
    def confirmed_candidate(self) -> RcsbReverseCandidate | None:
        confirmed = [
            item for item in self.candidates
            if item.descriptor_confirmed and item.heavy_element_match is not False
        ]
        return confirmed[0] if len(confirmed) == 1 else None

    @property
    def candidate_codes(self) -> tuple[str, ...]:
        return tuple(
            item.code for item in self.candidates if item.heavy_element_match is not False
        )

    def as_dict(self) -> dict[str, Any]:
        confirmed = self.confirmed_candidate
        return {
            "schema_version": 1,
            "query": {
                "canonical_smiles": self.canonical_smiles,
                "inchikey": self.inchikey,
                "expected_heavy_elements": self.expected_heavy_elements or {},
                "coordinates_uploaded": False,
            },
            "status": self.status,
            "confirmed_code": confirmed.code if confirmed else None,
            "candidates": [item.as_dict() for item in self.candidates],
            "warnings": list(self.warnings),
            "queried_at_utc": self.queried_at_utc,
            "from_cache": self.from_cache,
            "cache_path": str(self.cache_path),
        }


def _default_transport(url: str, body: bytes | None, timeout: float) -> bytes:
    """Perform a size-bounded request and reject redirects off RCSB hosts."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
        raise RcsbReverseSearchError(f"Refusing non-RCSB URL: {url}")
    headers = {"Accept": "application/json", "User-Agent": _USER_AGENT}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url, data=body, headers=headers, method="POST" if body is not None else "GET")
    try:
        response = urlopen(request, timeout=timeout)  # noqa: S310 - hosts pinned above
    except HTTPError as exc:
        if exc.code in {204, 404}:
            return b""
        raise RcsbReverseSearchError(f"RCSB HTTP {exc.code}: {exc.reason}") from exc
    except (URLError, OSError) as exc:
        raise RcsbReverseSearchError(f"RCSB request failed: {exc}") from exc
    with response:
        final_host = (urlparse(response.geturl()).hostname or "").lower()
        if final_host not in ALLOWED_HOSTS:
            raise RcsbReverseSearchError(f"Refusing redirect to non-RCSB host: {final_host}")
        data = response.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES:
        raise RcsbReverseSearchError("RCSB response exceeded the 2 MiB safety limit")
    return data


def _exact_inchikey_payload(inchikey: str) -> dict[str, Any]:
    return {
        "query": {
            "type": "terminal",
            "service": "text_chem",
            "parameters": {
                "attribute": "rcsb_chem_comp_descriptor.InChIKey",
                "operator": "exact_match",
                "value": inchikey,
            },
        },
        "request_options": {"paginate": {"start": 0, "rows": MAX_CANDIDATES}},
        "return_type": "mol_definition",
    }


def _graph_payload(canonical_smiles: str) -> dict[str, Any]:
    return {
        "query": {
            "type": "terminal",
            "service": "chemical",
            "parameters": {
                "value": canonical_smiles,
                "type": "descriptor",
                "descriptor_type": "SMILES",
                "match_type": "graph-exact",
            },
        },
        "request_options": {"paginate": {"start": 0, "rows": MAX_CANDIDATES}},
        "return_type": "mol_definition",
    }


def _decode_json(data: bytes, context: str) -> Mapping[str, Any]:
    if not data:
        return {}
    try:
        decoded = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RcsbReverseSearchError(f"RCSB returned invalid JSON for {context}") from exc
    if not isinstance(decoded, Mapping):
        raise RcsbReverseSearchError(f"RCSB returned an invalid object for {context}")
    return decoded


def _search_ids(
    payload: Mapping[str, Any], transport: Transport, timeout: float,
) -> list[tuple[str, float | None]]:
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    response = _decode_json(transport(SEARCH_URL, body, timeout), "chemical search")
    raw_results = response.get("result_set", [])
    if not isinstance(raw_results, list):
        raise RcsbReverseSearchError("RCSB search result_set is not a list")
    results: list[tuple[str, float | None]] = []
    seen: set[str] = set()
    for raw in raw_results:
        if isinstance(raw, Mapping):
            identifier = str(raw.get("identifier") or "").upper()
            raw_score = raw.get("score")
        else:
            identifier = str(raw or "").upper()
            raw_score = None
        if not _CODE_RE.fullmatch(identifier) or identifier in seen:
            continue
        try:
            score = float(raw_score) if raw_score is not None else None
        except (TypeError, ValueError):
            score = None
        seen.add(identifier)
        results.append((identifier, score))
        if len(results) >= MAX_CANDIDATES:
            break
    return results


def _metadata(code: str, transport: Transport, timeout: float) -> ChemicalComponentMetadata | None:
    data = transport(DATA_URL.format(code=code), None, timeout)
    if not data:
        return None
    decoded = _decode_json(data, f"chemical component {code}")
    chem = decoded.get("chem_comp")
    chem = chem if isinstance(chem, Mapping) else {}
    descriptor = decoded.get("rcsb_chem_comp_descriptor")
    descriptor = descriptor if isinstance(descriptor, Mapping) else {}
    smiles: str | None = None
    raw_descriptors = decoded.get("pdbx_chem_comp_descriptor")
    if isinstance(raw_descriptors, list):
        for item in raw_descriptors:
            if not isinstance(item, Mapping):
                continue
            kind = str(item.get("type") or "").upper()
            if "SMILES_CANONICAL" in kind:
                smiles = str(item.get("descriptor") or "").strip() or None
                break
    weight = chem.get("formula_weight")
    try:
        formula_weight = float(weight) if weight is not None else None
    except (TypeError, ValueError):
        formula_weight = None
    database_key = str(
        descriptor.get("InChIKey") or descriptor.get("inchikey") or ""
    ).strip().upper() or None
    return ChemicalComponentMetadata(
        code=code,
        name=str(chem.get("name") or "").strip() or None,
        formula=str(chem.get("formula") or "").strip() or None,
        formula_weight=formula_weight,
        component_type=str(chem.get("type") or "").strip() or None,
        inchikey=database_key,
        canonical_smiles=smiles,
    )


def _heavy_elements_from_formula(formula: str | None) -> dict[str, int] | None:
    """Parse simple CCD formulas; return None for mixtures or grouped formulas."""
    compact = re.sub(r"\s+", "", str(formula or ""))
    if not compact or not re.fullmatch(r"(?:[A-Z][a-z]?\d*)+", compact):
        return None
    counts: Counter[str] = Counter()
    for symbol, raw_count in re.findall(r"([A-Z][a-z]?)(\d*)", compact):
        if symbol != "H":
            counts[symbol] += int(raw_count or "1")
    return dict(sorted(counts.items()))


def _result_from_cache(data: Mapping[str, Any], cache_path: Path) -> RcsbReverseSearchResult:
    candidates: list[RcsbReverseCandidate] = []
    for raw in data.get("candidates", []):
        if not isinstance(raw, Mapping):
            continue
        metadata_data = raw.get("metadata")
        metadata = None
        if isinstance(metadata_data, Mapping):
            metadata = ChemicalComponentMetadata(
                code=str(metadata_data.get("code") or raw.get("code") or ""),
                name=metadata_data.get("name"),
                formula=metadata_data.get("formula"),
                formula_weight=metadata_data.get("formula_weight"),
                component_type=metadata_data.get("component_type"),
                inchikey=metadata_data.get("inchikey"),
                canonical_smiles=metadata_data.get("canonical_smiles"),
            )
        candidates.append(RcsbReverseCandidate(
            code=str(raw.get("code") or ""),
            match_method=str(raw.get("match_method") or "unknown"),
            descriptor_confirmed=bool(raw.get("descriptor_confirmed", False)),
            score=float(raw["score"]) if raw.get("score") is not None else None,
            metadata=metadata,
            heavy_element_match=(
                bool(raw.get("heavy_element_match"))
                if raw.get("heavy_element_match") is not None else None
            ),
        ))
    query = data.get("query")
    query = query if isinstance(query, Mapping) else {}
    return RcsbReverseSearchResult(
        canonical_smiles=str(query.get("canonical_smiles") or ""),
        inchikey=str(query.get("inchikey") or "") or None,
        status=str(data.get("status") or "unavailable"),
        candidates=tuple(candidates),
        warnings=tuple(str(item) for item in data.get("warnings", [])),
        queried_at_utc=str(data.get("queried_at_utc") or ""),
        from_cache=True,
        cache_path=cache_path,
        expected_heavy_elements={
            str(key): int(value)
            for key, value in (query.get("expected_heavy_elements") or {}).items()
        } or None,
    )


def reverse_search_rcsb(
    canonical_smiles: str,
    inchikey: str | None,
    cache_dir: Path,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    transport: Transport | None = None,
    expected_heavy_elements: Mapping[str, int] | None = None,
) -> RcsbReverseSearchResult:
    """Search the CCD by exact InChIKey, then by graph as a candidate fallback."""
    canonical_smiles = str(canonical_smiles or "").strip()
    inchikey = str(inchikey or "").strip().upper() or None
    if not canonical_smiles:
        raise ValidationError("Canonical SMILES is required for RCSB reverse search")
    if inchikey is not None and not _INCHIKEY_RE.fullmatch(inchikey):
        raise ValidationError(f"Invalid InChIKey: {inchikey!r}")
    normalized_heavy = {
        str(symbol): int(count)
        for symbol, count in sorted((expected_heavy_elements or {}).items())
        if str(symbol) != "H" and int(count) > 0
    }
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_key = hashlib.sha256(json.dumps(
        {
            "schema": 1,
            "smiles": canonical_smiles,
            "inchikey": inchikey,
            "expected_heavy_elements": normalized_heavy,
        },
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    ).encode("ascii")).hexdigest()
    cache_path = cache_dir / f"rcsb_reverse_{cache_key}.json"
    if cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            ttl = (
                FAILURE_CACHE_TTL_SECONDS
                if cached.get("status") == "unavailable"
                else CACHE_TTL_SECONDS
            )
            if time.time() - cache_path.stat().st_mtime <= ttl:
                return _result_from_cache(cached, cache_path)
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            pass

    transport = transport or _default_transport
    warnings: list[str] = []
    raw_hits: list[tuple[str, float | None]] = []
    method = ""
    request_succeeded = False
    if inchikey:
        try:
            raw_hits = _search_ids(_exact_inchikey_payload(inchikey), transport, timeout)
            request_succeeded = True
            method = "inchikey-exact"
        except (RcsbReverseSearchError, HTTPError, URLError, OSError) as exc:
            warnings.append(f"Exact InChIKey search unavailable: {exc}")
    if not raw_hits:
        try:
            raw_hits = _search_ids(_graph_payload(canonical_smiles), transport, timeout)
            request_succeeded = True
            method = "graph-exact-candidate"
            if raw_hits:
                warnings.append(
                    "RCSB graph-exact may include substructure matches; these hits are candidates only."
                )
        except (RcsbReverseSearchError, HTTPError, URLError, OSError) as exc:
            warnings.append(f"Graph search unavailable: {exc}")

    candidates: list[RcsbReverseCandidate] = []
    for code, score in raw_hits:
        metadata = None
        try:
            metadata = _metadata(code, transport, timeout)
        except (RcsbReverseSearchError, HTTPError, URLError, OSError) as exc:
            warnings.append(f"Metadata unavailable for {code}: {exc}")
        key_conflict = bool(
            method == "inchikey-exact" and metadata and metadata.inchikey
            and metadata.inchikey != inchikey
        )
        if key_conflict:
            warnings.append(f"RCSB metadata InChIKey contradicted the exact-search hit {code}")
        candidate_heavy = _heavy_elements_from_formula(metadata.formula if metadata else None)
        heavy_match = (
            candidate_heavy == normalized_heavy
            if normalized_heavy and candidate_heavy is not None else None
        )
        if heavy_match is False:
            warnings.append(
                f"Rejected {code}: selected heavy elements={normalized_heavy}, "
                f"RCSB formula heavy elements={candidate_heavy}."
            )
        confirmed = bool(
            (method == "inchikey-exact" and not key_conflict)
            or (inchikey and metadata and metadata.inchikey == inchikey)
        ) and heavy_match is not False
        candidates.append(RcsbReverseCandidate(
            code=code,
            match_method=method,
            descriptor_confirmed=confirmed,
            score=score,
            metadata=metadata,
            heavy_element_match=heavy_match,
        ))

    eligible = [item for item in candidates if item.heavy_element_match is not False]
    confirmed_count = sum(item.descriptor_confirmed for item in eligible)
    if confirmed_count == 1:
        status = "exact_unique"
    elif confirmed_count > 1:
        status = "exact_ambiguous"
    elif eligible:
        status = "graph_candidates"
    elif candidates:
        status = "element_mismatch"
    elif request_succeeded:
        status = "no_match"
    else:
        status = "unavailable"
    result = RcsbReverseSearchResult(
        canonical_smiles=canonical_smiles,
        inchikey=inchikey,
        status=status,
        candidates=tuple(candidates),
        warnings=tuple(warnings),
        queried_at_utc=datetime.now(timezone.utc).isoformat(),
        from_cache=False,
        cache_path=cache_path,
        expected_heavy_elements=normalized_heavy or None,
    )
    temporary = cache_path.with_name(cache_path.name + ".tmp")
    temporary.write_text(
        json.dumps(result.as_dict(), indent=2, ensure_ascii=False), encoding="utf-8",
    )
    temporary.replace(cache_path)
    return result


__all__ = [
    "ChemicalComponentMetadata",
    "RcsbReverseCandidate",
    "RcsbReverseSearchError",
    "RcsbReverseSearchResult",
    "reverse_search_rcsb",
]
