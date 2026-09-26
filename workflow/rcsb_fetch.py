"""Direct fetch of a ligand's authoritative 3D structure from the public RCSB
Chemical Component Dictionary (no login, no upload).

RCSB serves each chemical component's *ideal* (and *model*) coordinates - with
bond orders and elements - as an SDF at a stable public URL, e.g.
``https://files.rcsb.org/ligands/download/ATP_ideal.sdf``.  AutoGMX downloads that
structure over a pinned-host, size-bounded HTTPS request and then parameterizes it
locally with ACPYPE (native or via WSL2).  The download is a candidate reference
structure: protonation/tautomer/charge must still be reviewed for the experiment.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .errors import ValidationError, WorkflowError
from .ligand_identity import UNKNOWN_LIGAND_CODES, parse_ligand_code_input
from . import __version__

RCSB_HOST = "files.rcsb.org"
_LIGAND_URL = "https://files.rcsb.org/ligands/download/{code}_{kind}.sdf"
DEFAULT_TIMEOUT_SECONDS = 20.0
MAX_STRUCTURE_BYTES = 5 * 1024 * 1024
CACHE_TTL_SECONDS = 30 * 24 * 60 * 60
_CODE_RE = re.compile(r"^[A-Za-z0-9]{1,5}$")
_USER_AGENT = f"AutoGMX/{__version__} RCSB-ligand-read-only"
_EMPTY_PLACEHOLDER_CODES = UNKNOWN_LIGAND_CODES


class RcsbError(WorkflowError):
    """Raised when an RCSB ligand structure cannot be fetched or parsed."""


@dataclass(frozen=True)
class LigandStructure:
    code: str
    path: Path
    source: str          # 'ideal' or 'model'
    url: str
    sha256: str
    atom_count: int
    bond_count: int
    from_cache: bool


def validate_ligand_code(code: str) -> str:
    """Validate a PDB Chemical Component code (1-5 alphanumeric, usually 3)."""
    text = str(code or "").strip().upper()
    parsed = parse_ligand_code_input(text)
    if parsed.record_words:
        raise ValidationError(
            "HETATM/ATOM 是 PDB 坐标记录类型，不是配体化学组分代码。"
            "应读取第 18-20 列的残基名；若为 UNL，请直接参数化当前选中的配体坐标。"
        )
    if len(parsed.tokens) > 1:
        details = ", ".join(parsed.candidates or parsed.placeholders or parsed.invalid)
        raise ValidationError(
            f"检测到多个配体代码/标记：{details}。RCSB 每次只接受一个真实 CCD 代码；"
            "UNL/LIG 等占位符应忽略，多个真实候选必须分别核对后选择。"
        )
    if not _CODE_RE.match(text):
        raise ValidationError(
            f"配体代码必须是 1-5 位字母数字（PDB 化学组分代码，如 ATP/HEM/LIG），得到：{code!r}"
        )
    if text in _EMPTY_PLACEHOLDER_CODES:
        raise ValidationError(
            f"{text} 是通用/未知配体占位符，不能证明具体化学身份，也不能作为 RCSB 参数化结构。"
            "请提供该配体真实的 PDB CCD 代码，或改用带键级的 SDF/MOL2/SMILES；"
            "若要保留对接构象，请直接对当前选中的配体坐标执行 ACPYPE。"
        )
    return text


def _default_opener(url: str, timeout: float) -> bytes:
    """Fetch bytes from a pinned RCSB URL, rejecting cross-host redirects."""
    request = Request(url, headers={"User-Agent": _USER_AGENT})
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - host pinned below
        final_host = response.geturl().split("/")[2].lower()
        if final_host != RCSB_HOST:
            raise RcsbError(f"拒绝非 RCSB 主机的重定向：{final_host}")
        return response.read(MAX_STRUCTURE_BYTES + 1)


def _counts_from_sdf(text: str) -> tuple[int, int]:
    """Return declared ``(atoms, bonds)`` for V2000 or V3000 SDF data."""
    lines = text.splitlines()
    if len(lines) >= 4:
        counts = lines[3]
        try:
            return int(counts[0:3]), int(counts[3:6])
        except ValueError:
            pass
    match = re.search(r"^M\s+V30\s+COUNTS\s+(\d+)\s+(\d+)\b", text, re.M)
    if match:
        return int(match.group(1)), int(match.group(2))
    return 0, 0


def _validate_sdf_structure(data: bytes, code: str, kind: str) -> tuple[int, int]:
    """Reject placeholder/truncated SDF data before Open Babel or ACPYPE sees it."""
    text = data.decode("utf-8", errors="replace")
    atoms, bonds = _counts_from_sdf(text)
    if atoms <= 0:
        raise RcsbError(
            f"RCSB {code}_{kind}.sdf 不含原子坐标；该代码可能是未知组分占位符。"
            "请使用真实 CCD 代码，或提供该配体的 SDF/MOL2/SMILES。"
        )
    if atoms > 1 and bonds <= 0:
        raise RcsbError(
            f"RCSB {code}_{kind}.sdf 声明了 {atoms} 个原子但没有化学键，"
            "不能可靠生成 GAFF2 参数。"
        )
    return atoms, bonds


def _looks_like_sdf(data: bytes) -> bool:
    return b"V2000" in data or b"V3000" in data or b"$$$$" in data


def fetch_ligand_structure(
    code: str,
    dest_dir: Path,
    *,
    prefer: str = "ideal",
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    cache_dir: Path | None = None,
    opener: Callable[[str, float], bytes] | None = None,
) -> LigandStructure:
    """Download ``{CODE}_ideal.sdf`` (fallback ``_model.sdf``) from RCSB.

    ``opener(url, timeout) -> bytes`` is injectable so callers/tests can avoid the
    network.  Results are cached for 30 days.
    """
    code = validate_ligand_code(code)
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = Path(cache_dir) if cache_dir else dest_dir
    cache_dir.mkdir(parents=True, exist_ok=True)
    opener = opener or _default_opener
    kinds = ["ideal", "model"] if prefer == "ideal" else ["model", "ideal"]
    errors: list[str] = []
    for kind in kinds:
        url = _LIGAND_URL.format(code=code, kind=kind)
        cached = cache_dir / f"{code}_{kind}.sdf"
        from_cache = (
            cached.is_file()
            and cached.stat().st_size > 0
            and (time.time() - cached.stat().st_mtime) < CACHE_TTL_SECONDS
        )
        if from_cache:
            data = cached.read_bytes()
        else:
            try:
                data = opener(url, timeout)
            except (HTTPError, URLError, OSError, RcsbError) as exc:
                errors.append(f"{kind}: {exc}")
                continue
            if len(data) > MAX_STRUCTURE_BYTES:
                errors.append(f"{kind}: 文件超过大小上限 {MAX_STRUCTURE_BYTES} 字节")
                continue
            if not _looks_like_sdf(data):
                errors.append(f"{kind}: 返回内容不是有效的 SDF")
                continue
        try:
            atoms, bonds = _validate_sdf_structure(data, code, kind)
        except RcsbError as exc:
            errors.append(f"{kind}: {exc}")
            continue
        if not from_cache:
            cached.write_bytes(data)
        destination = dest_dir / f"{code}_{kind}.sdf"
        if destination != cached:
            destination.write_bytes(data)
        return LigandStructure(
            code=code, path=destination, source=kind, url=url,
            sha256=hashlib.sha256(data).hexdigest(),
            atom_count=atoms, bond_count=bonds, from_cache=from_cache,
        )
    raise RcsbError(f"无法从 RCSB 获取配体 {code} 的结构（已尝试 ideal/model）：" + "; ".join(errors))
