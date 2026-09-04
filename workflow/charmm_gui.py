"""Read-only access to the public CHARMM-GUI small-molecule catalogue.

This module deliberately implements only a narrow, auditable integration:

* GET the public CHARMM Small Molecule Library (CSML) archive;
* cache the parsed catalogue locally for seven days;
* present possible matches for explicit user confirmation; and
* download a confirmed public PDB while recording its provenance and digest.

It never uploads a structure, calls a private/undocumented API, logs in, or
stores credentials.  A CSML hit is not proof that two molecules have identical
protonation, oxidation, atom naming, or force-field compatibility.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Any, Callable, Iterable, Mapping, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .components import AtomRecord, Component
from .errors import WorkflowError
from . import __version__


CSML_HOST = "www.charmm-gui.org"
CSML_CATALOG_URL = f"https://{CSML_HOST}/?doc=archive&lib=csml"
DEFAULT_TIMEOUT_SECONDS = 15.0
CACHE_TTL_SECONDS = 7 * 24 * 60 * 60
MAX_CATALOG_BYTES = 20 * 1024 * 1024
MAX_PDB_BYTES = 5 * 1024 * 1024
CSM_ID_PATTERN = re.compile(r"^[A-Z0-9]{1,12}$")
_TOPOLOGY_PATTERN = re.compile(
    r"\b((?:top|toppar)[A-Za-z0-9_.+\-]*\.(?:rtf|str))\b", re.IGNORECASE
)
_CACHE_FILENAME = "charmm_gui_csml_v1.json"
_USER_AGENT = f"AutoGMX/{__version__} CSML-read-only"
_GENERIC_RESIDUE_NAMES = {"HET", "LIG", "MOL", "UNK", "UNL"}


class CsmlError(WorkflowError):
    """Raised when CSML data cannot be fetched or safely interpreted."""


@dataclass(frozen=True)
class CsmlEntry:
    """One public CSML catalogue row."""

    csm_id: str
    name: str
    charge: float
    topology: str
    download_url: str | None
    source_url: str = CSML_CATALOG_URL
    offline_hint: bool = False


@dataclass(frozen=True)
class CsmlCatalog:
    """A catalogue snapshot with cache/network provenance."""

    entries: tuple[CsmlEntry, ...]
    fetched_at_utc: str
    source_url: str = CSML_CATALOG_URL
    from_cache: bool = False
    stale: bool = False
    network_error: str | None = None


@dataclass(frozen=True)
class ComponentFingerprint:
    """Conservative, coordinate-free component fingerprint.

    PDB files do not reliably encode bond order or protonation.  Consequently
    this fingerprint is suitable for candidate retrieval, not identity proof.
    """

    component_id: str
    residue_names: tuple[str, ...]
    atom_count: int
    heavy_atom_count: int
    element_counts: tuple[tuple[str, int], ...]
    charge_hint: float | None
    sha256: str


@dataclass(frozen=True)
class CsmlCandidate:
    """Heuristic CSML match that must be explicitly confirmed by a user."""

    entry: CsmlEntry
    score: int
    reasons: tuple[str, ...]
    component_fingerprint_sha256: str
    requires_user_confirmation: bool = True


@dataclass(frozen=True)
class CsmlLookupResult:
    """Candidate lookup result; this type intentionally has no selected item."""

    fingerprint: ComponentFingerprint
    candidates: tuple[CsmlCandidate, ...]
    requires_user_confirmation: bool = True
    source_url: str = CSML_CATALOG_URL
    from_cache: bool = False
    stale_cache: bool = False
    network_error: str | None = None
    offline_hints: tuple[CsmlEntry, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class PdbDownload:
    """Verified local PDB and its provenance sidecar."""

    path: Path
    metadata_path: Path
    sha256: str
    size_bytes: int
    source_url: str
    csm_id: str


@dataclass
class _Cell:
    text_parts: list[str] = field(default_factory=list)
    links: list[tuple[str, str]] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(" ".join(self.text_parts).split())


class _CsmlHtmlParser(HTMLParser):
    """Small table parser tolerant of nested tags in the public archive."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[_Cell]] = []
        self._row: list[_Cell] | None = None
        self._cell: _Cell | None = None
        self._anchor_href: str | None = None
        self._anchor_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key.lower(): value or "" for key, value in attrs}
        tag = tag.lower()
        if tag == "tr":
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            self._cell = _Cell()
        elif tag == "a" and self._cell is not None:
            self._anchor_href = attributes.get("href")
            self._anchor_text = []
        elif tag == "img" and self._cell is not None:
            alt = attributes.get("alt", "").strip()
            title = attributes.get("title", "").strip()
            if alt:
                self._cell.text_parts.append(alt)
            if title and title != alt:
                self._cell.text_parts.append(title)

    def handle_data(self, data: str) -> None:
        if self._cell is not None and data.strip():
            self._cell.text_parts.append(data)
        if self._anchor_href is not None and data.strip():
            self._anchor_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "a" and self._cell is not None and self._anchor_href is not None:
            text = " ".join(" ".join(self._anchor_text).split())
            self._cell.links.append((self._anchor_href, text))
            self._anchor_href = None
            self._anchor_text = []
        elif tag in {"td", "th"} and self._row is not None and self._cell is not None:
            self._row.append(self._cell)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None
            self._cell = None


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validated_public_url(url: str, *, context: str) -> str:
    """Return a normalized URL only when it targets the fixed public host."""
    absolute = urljoin(CSML_CATALOG_URL, url)
    parts = urlsplit(absolute)
    if (
        parts.scheme.lower() != "https"
        or (parts.hostname or "").lower() != CSML_HOST
        or parts.username is not None
        or parts.password is not None
    ):
        raise CsmlError(f"Unsafe {context} URL rejected: only https://{CSML_HOST}/ is allowed")
    sensitive_names = {"access_token", "api_key", "auth", "password", "passwd", "token"}
    if any(name.lower() in sensitive_names for name, _value in parse_qsl(parts.query, keep_blank_values=True)):
        raise CsmlError(f"Credential-bearing {context} URL rejected")
    # Fragments are irrelevant to GET/provenance; user-info was rejected above.
    return urlunsplit(("https", CSML_HOST, parts.path or "/", parts.query, ""))


class _SameOriginRedirectHandler(HTTPRedirectHandler):
    """Reject an unsafe Location before urllib sends the redirected request."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        target = urljoin(req.full_url, newurl)
        safe_target = _validated_public_url(target, context="redirect target")
        return super().redirect_request(req, fp, code, msg, headers, safe_target)


def _safe_urlopen(request: Request, *, timeout: float):
    """Open one request with pre-request same-origin redirect validation."""
    return build_opener(_SameOriginRedirectHandler()).open(request, timeout=timeout)


def _parse_charge(value: str) -> float | None:
    match = re.fullmatch(r"\s*([+\-]?\d+(?:\.\d+)?)\s*", value)
    if not match:
        return None
    return float(match.group(1))


def parse_csml_catalog(html: str) -> tuple[CsmlEntry, ...]:
    """Parse public CSML HTML into catalogue entries.

    The parser consumes ordinary table markup and does not depend on an
    undocumented endpoint or script payload.
    """
    parser = _CsmlHtmlParser()
    parser.feed(html)
    current_topology = ""
    entries: list[CsmlEntry] = []
    seen: set[tuple[str, str]] = set()

    for row in parser.rows:
        # The public page has changed presentation details over time.  Include
        # link targets when locating the enclosing topology filename so image-
        # only topology rows remain parseable without executing page scripts.
        row_text = " ".join(
            [cell.text for cell in row]
            + [href for cell in row for href, _link_text in cell.links]
        )
        topology_match = _TOPOLOGY_PATTERN.search(row_text)
        if topology_match:
            current_topology = topology_match.group(1)

        if len(row) < 3:
            continue
        csm_id = row[0].text.strip().upper()
        if not CSM_ID_PATTERN.fullmatch(csm_id):
            continue
        charge = _parse_charge(row[2].text)
        if charge is None:
            continue
        name = row[1].text.strip()
        if not name:
            continue

        download_url: str | None = None
        for cell in row[3:]:
            for href, link_text in cell.links:
                lower_href = href.lower()
                if "download" not in link_text.lower() and not lower_href.endswith(".pdb"):
                    continue
                try:
                    download_url = _validated_public_url(href, context="CSML download")
                except CsmlError:
                    # A foreign link in page content is never followed or exposed
                    # as a downloadable candidate.
                    continue
                break
            if download_url:
                break

        key = (csm_id, current_topology)
        if key in seen:
            continue
        seen.add(key)
        entries.append(
            CsmlEntry(
                csm_id=csm_id,
                name=name,
                charge=charge,
                topology=current_topology,
                download_url=download_url,
            )
        )

    if not entries:
        raise CsmlError("CHARMM-GUI CSML page contained no recognizable catalogue rows")
    return tuple(entries)


def _response_url(response: Any, requested_url: str) -> str:
    getter = getattr(response, "geturl", None)
    return str(getter()) if callable(getter) else requested_url


def _read_limited(response: Any, limit: int, *, label: str) -> bytes:
    headers = getattr(response, "headers", {})
    content_length = None
    if headers is not None:
        try:
            content_length = headers.get("Content-Length")
        except AttributeError:
            content_length = None
    if content_length:
        try:
            if int(content_length) > limit:
                raise CsmlError(f"{label} exceeds the {limit}-byte safety limit")
        except ValueError:
            pass

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = response.read(min(64 * 1024, limit + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > limit:
            raise CsmlError(f"{label} exceeds the {limit}-byte safety limit")
    return b"".join(chunks)


def _open_get(
    url: str,
    *,
    timeout: float,
    opener: Callable[..., Any],
    max_bytes: int,
    label: str,
) -> bytes:
    safe_url = _validated_public_url(url, context=label)
    request = Request(safe_url, headers={"User-Agent": _USER_AGENT, "Accept": "text/html,*/*"}, method="GET")
    response: Any = None
    try:
        response = opener(request, timeout=timeout)
        _validated_public_url(_response_url(response, safe_url), context=f"redirected {label}")
        return _read_limited(response, max_bytes, label=label)
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()


def _entry_from_json(item: Mapping[str, Any]) -> CsmlEntry:
    csm_id = str(item["csm_id"]).upper()
    if not CSM_ID_PATTERN.fullmatch(csm_id):
        raise ValueError("invalid cached CSM ID")
    source_url = _validated_public_url(str(item.get("source_url", CSML_CATALOG_URL)), context="cached source")
    raw_download = item.get("download_url")
    download_url = (
        _validated_public_url(str(raw_download), context="cached download") if raw_download else None
    )
    return CsmlEntry(
        csm_id=csm_id,
        name=str(item["name"]),
        charge=float(item["charge"]),
        topology=str(item.get("topology", "")),
        download_url=download_url,
        source_url=source_url,
        # Cached network entries may never turn into offline built-ins.
        offline_hint=False,
    )


def _read_cache(cache_path: Path) -> tuple[tuple[CsmlEntry, ...], float, str] | None:
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        if payload.get("source_url") != CSML_CATALOG_URL:
            return None
        fetched_epoch = float(payload["fetched_epoch"])
        fetched_at = str(payload["fetched_at_utc"])
        entries = tuple(_entry_from_json(item) for item in payload["entries"])
        if not entries:
            return None
        return entries, fetched_epoch, fetched_at
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError, CsmlError):
        return None


def _write_cache(cache_path: Path, entries: Sequence[CsmlEntry], fetched_epoch: float, fetched_at: str) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "source_url": CSML_CATALOG_URL,
        "fetched_epoch": fetched_epoch,
        "fetched_at_utc": fetched_at,
        "entries": [asdict(entry) for entry in entries],
    }
    handle, temp_name = tempfile.mkstemp(prefix=f".{cache_path.name}.", suffix=".tmp", dir=cache_path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
        temp_path.replace(cache_path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def fetch_csml_catalog(
    cache_dir: Path,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    cache_ttl: float = CACHE_TTL_SECONDS,
    force_refresh: bool = False,
    opener: Callable[..., Any] = _safe_urlopen,
    now: Callable[[], float] = time.time,
) -> CsmlCatalog:
    """Fetch or load the public CSML catalogue.

    A fresh cache prevents a network request.  If refreshing fails, a valid
    stale cache is returned with ``stale=True`` and ``network_error`` populated;
    otherwise :class:`CsmlError` is raised for the high-level lookup to handle.
    """
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    if cache_ttl < 0:
        raise ValueError("cache_ttl cannot be negative")
    cache_path = Path(cache_dir) / _CACHE_FILENAME
    cached = _read_cache(cache_path) if cache_path.is_file() else None
    current_time = now()
    if cached and not force_refresh and current_time - cached[1] <= cache_ttl:
        return CsmlCatalog(cached[0], cached[2], from_cache=True)

    try:
        body = _open_get(
            CSML_CATALOG_URL,
            timeout=timeout,
            opener=opener,
            max_bytes=MAX_CATALOG_BYTES,
            label="CSML catalogue",
        )
        entries = parse_csml_catalog(body.decode("utf-8", errors="replace"))
        fetched_at = datetime.fromtimestamp(current_time, timezone.utc).isoformat()
        _write_cache(cache_path, entries, current_time, fetched_at)
        return CsmlCatalog(entries, fetched_at)
    except (CsmlError, HTTPError, URLError, TimeoutError, OSError) as exc:
        message = f"CHARMM-GUI CSML GET failed: {exc}"
        if cached:
            return CsmlCatalog(
                cached[0], cached[2], from_cache=True, stale=True, network_error=message
            )
        raise CsmlError(message) from exc


def component_fingerprint(
    component: Component,
    atoms: Iterable[AtomRecord],
    *,
    charge_hint: float | None = None,
) -> ComponentFingerprint:
    """Build a stable fingerprint from one recognized component."""
    selected_indices = set(component.atom_indices)
    selected_atoms = [atom for atom in atoms if atom.source_index in selected_indices]
    if len(selected_atoms) != component.atom_count:
        raise CsmlError(
            f"Cannot fingerprint {component.id}: expected {component.atom_count} atoms, found {len(selected_atoms)}"
        )
    counts = Counter((atom.element or atom.name[:1] or "?").strip().upper() for atom in selected_atoms)
    element_counts = tuple(sorted((element, count) for element, count in counts.items() if element))
    residue_names = tuple(sorted({name.strip().upper() for name in component.residue_names if name.strip()}))
    canonical = {
        "component_id": component.id,
        "residue_names": residue_names,
        "atom_count": component.atom_count,
        "heavy_atom_count": sum(count for element, count in element_counts if element != "H"),
        "element_counts": element_counts,
        "charge_hint": charge_hint,
    }
    digest = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    ).hexdigest()
    return ComponentFingerprint(sha256=digest, **canonical)


def _looks_like_nadp(fingerprint: ComponentFingerprint) -> bool:
    names = set(fingerprint.residue_names)
    if names & {"NADP", "NADPH", "NAP", "NDP", "NDPH"}:
        return True
    counts = dict(fingerprint.element_counts)
    # Broad enough to find an NADP(H)-like cofactor, deliberately not an
    # identity assertion.  The current public variants contain three P atoms.
    return (
        40 <= fingerprint.heavy_atom_count <= 60
        and counts.get("C", 0) >= 20
        and counts.get("N", 0) >= 7
        and counts.get("O", 0) >= 15
        and counts.get("P", 0) == 3
    )


def _nadp_offline_hints(fingerprint: ComponentFingerprint) -> tuple[CsmlEntry, ...]:
    if not _looks_like_nadp(fingerprint):
        return ()
    topology = "toppar_all36_na_nad_ppi.str"
    # These are hints copied from the public catalogue.  URLs are intentionally
    # absent: after a network failure they cannot be revalidated or downloaded.
    return (
        CsmlEntry("NADP", "OXIDIZED NICOTINAMIDE ADENINE DINUCLEOTIDE", -2.0, topology, None, offline_hint=True),
        CsmlEntry("NAP", "OXIDIZED NICOTINAMIDE ADENINE DINUCLEOTIDE, NADP+", -2.0, topology, None, offline_hint=True),
        CsmlEntry("NDP", "REDUCED NICOTINAMIDE ADENINE DINUCLEOTIDE, NADPH", -3.0, topology, None, offline_hint=True),
        CsmlEntry("NDPH", "REDUCED NICOTINAMIDE ADENINE DINUCLEOTIDE", -3.0, topology, None, offline_hint=True),
    )


def match_csml_candidates(
    fingerprint: ComponentFingerprint,
    entries: Iterable[CsmlEntry],
    *,
    limit: int = 12,
) -> tuple[CsmlCandidate, ...]:
    """Return name/charge-based possibilities, never an automatic selection."""
    if limit <= 0:
        return ()
    names = set(fingerprint.residue_names) - _GENERIC_RESIDUE_NAMES
    search_terms = set(names)
    if _looks_like_nadp(fingerprint):
        search_terms.update({"NADP", "NADPH", "NAP", "NDP", "NDPH"})

    candidates: list[CsmlCandidate] = []
    for entry in entries:
        identifier = entry.csm_id.upper()
        upper_name = entry.name.upper()
        score = 0
        reasons: list[str] = []
        if identifier in names:
            score += 100
            reasons.append("exact residue-name/CSM-ID match")
        elif identifier in search_terms:
            score += 75
            reasons.append("cofactor-family identifier match")
        else:
            matched_terms = sorted(term for term in search_terms if len(term) >= 3 and term in upper_name)
            if matched_terms:
                score += 45
                reasons.append("catalogue name contains " + ", ".join(matched_terms))
        # Charge alone is far too weak to produce a candidate, but it can rank
        # name-derived possibilities and visibly expose a mismatch.
        if score and fingerprint.charge_hint is not None:
            if abs(entry.charge - fingerprint.charge_hint) <= 1e-6:
                score += 15
                reasons.append("charge hint agrees")
            else:
                score -= 5
                reasons.append(
                    f"charge differs (component hint {fingerprint.charge_hint:g}, CSML {entry.charge:g})"
                )
        if score:
            candidates.append(
                CsmlCandidate(entry, score, tuple(reasons), fingerprint.sha256)
            )
    candidates.sort(key=lambda item: (-item.score, item.entry.csm_id, item.entry.topology))
    return tuple(candidates[:limit])


def lookup_component_in_csml(
    component: Component,
    atoms: Iterable[AtomRecord],
    cache_dir: Path,
    *,
    charge_hint: float | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    force_refresh: bool = False,
    opener: Callable[..., Any] = _safe_urlopen,
    now: Callable[[], float] = time.time,
) -> CsmlLookupResult:
    """Look up one component without uploading it or selecting a result."""
    fingerprint = component_fingerprint(component, atoms, charge_hint=charge_hint)
    try:
        catalog = fetch_csml_catalog(
            cache_dir,
            timeout=timeout,
            force_refresh=force_refresh,
            opener=opener,
            now=now,
        )
    except CsmlError as exc:
        return CsmlLookupResult(
            fingerprint=fingerprint,
            candidates=(),
            network_error=str(exc),
            offline_hints=_nadp_offline_hints(fingerprint),
        )

    return CsmlLookupResult(
        fingerprint=fingerprint,
        candidates=match_csml_candidates(fingerprint, catalog.entries),
        from_cache=catalog.from_cache,
        stale_cache=catalog.stale,
        network_error=catalog.network_error,
        offline_hints=_nadp_offline_hints(fingerprint) if catalog.network_error else (),
    )


def _validate_pdb_bytes(data: bytes) -> None:
    if b"\x00" in data:
        raise CsmlError("Downloaded PDB contains NUL bytes")
    text = data.decode("utf-8", errors="replace")
    prefix = text.lstrip()[:64].lower()
    if prefix.startswith("<!doctype html") or prefix.startswith("<html"):
        raise CsmlError("CSML download returned HTML instead of a PDB")
    if not any(line.startswith(("ATOM  ", "HETATM")) for line in text.splitlines()):
        raise CsmlError("CSML download contains no ATOM/HETATM PDB records")


def download_csml_pdb(
    candidate: CsmlCandidate,
    destination_dir: Path,
    *,
    user_confirmed: bool,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = MAX_PDB_BYTES,
    overwrite: bool = False,
    opener: Callable[..., Any] = _safe_urlopen,
) -> PdbDownload:
    """Download a user-confirmed CSML PDB and write SHA-256 provenance.

    Confirmation is an explicit keyword-only argument.  Offline hints and
    candidates without a public URL are not downloadable.
    """
    if not user_confirmed:
        raise CsmlError("CSML candidate must be explicitly confirmed before download")
    entry = candidate.entry
    csm_id = entry.csm_id.upper()
    if not CSM_ID_PATTERN.fullmatch(csm_id):
        raise CsmlError(f"Invalid CSM ID: {entry.csm_id!r}")
    if entry.offline_hint or not entry.download_url:
        raise CsmlError("Offline/unverified CSML hints cannot be downloaded")
    if timeout <= 0 or max_bytes <= 0:
        raise ValueError("timeout and max_bytes must be positive")

    source_url = _validated_public_url(entry.download_url, context="CSML PDB download")
    try:
        data = _open_get(
            source_url,
            timeout=timeout,
            opener=opener,
            max_bytes=max_bytes,
            label="CSML PDB",
        )
    except (CsmlError, HTTPError, URLError, TimeoutError, OSError) as exc:
        if isinstance(exc, CsmlError):
            raise
        raise CsmlError(f"CHARMM-GUI CSML PDB GET failed: {exc}") from exc
    _validate_pdb_bytes(data)

    directory = Path(destination_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{csm_id}.pdb"
    metadata_path = directory / f"{csm_id}.pdb.source.json"
    if not overwrite and (path.exists() or metadata_path.exists()):
        raise CsmlError(f"Refusing to overwrite an existing CSML download: {path}")
    digest = hashlib.sha256(data).hexdigest()
    metadata = {
        "schema_version": 1,
        "csm_id": csm_id,
        "name": entry.name,
        "charge": entry.charge,
        "topology": entry.topology,
        "source_url": source_url,
        "catalog_url": CSML_CATALOG_URL,
        "downloaded_at_utc": _now_utc_iso(),
        "size_bytes": len(data),
        "sha256": digest,
        "component_fingerprint_sha256": candidate.component_fingerprint_sha256,
        "user_confirmed": True,
    }

    # Write both files via temporary files in the final directory.  If metadata
    # writing fails, remove the just-created PDB rather than leave it untracked.
    pdb_handle, pdb_temp_name = tempfile.mkstemp(prefix=f".{csm_id}.", suffix=".pdb.tmp", dir=directory)
    pdb_temp = Path(pdb_temp_name)
    meta_temp: Path | None = None
    try:
        with os.fdopen(pdb_handle, "wb") as stream:
            stream.write(data)
        meta_handle, meta_temp_name = tempfile.mkstemp(
            prefix=f".{csm_id}.", suffix=".json.tmp", dir=directory
        )
        meta_temp = Path(meta_temp_name)
        with os.fdopen(meta_handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(metadata, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
        pdb_temp.replace(path)
        try:
            meta_temp.replace(metadata_path)
        except OSError:
            path.unlink(missing_ok=True)
            raise
    finally:
        pdb_temp.unlink(missing_ok=True)
        if meta_temp is not None:
            meta_temp.unlink(missing_ok=True)

    return PdbDownload(path, metadata_path, digest, len(data), source_url, csm_id)


__all__ = [
    "CACHE_TTL_SECONDS",
    "CSML_CATALOG_URL",
    "CSML_HOST",
    "CSM_ID_PATTERN",
    "MAX_PDB_BYTES",
    "ComponentFingerprint",
    "CsmlCandidate",
    "CsmlCatalog",
    "CsmlEntry",
    "CsmlError",
    "CsmlLookupResult",
    "PdbDownload",
    "component_fingerprint",
    "download_csml_pdb",
    "fetch_csml_catalog",
    "lookup_component_in_csml",
    "match_csml_candidates",
    "parse_csml_catalog",
]
