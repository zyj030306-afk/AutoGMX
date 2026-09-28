"""Definition-scoped, run-local FEL surface reuse."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Any, Iterator

import numpy as np

from workflow.file_identity import exact_sha256


@dataclass(frozen=True)
class FELSurfaceData:
    free_energy: np.ndarray
    xedges: np.ndarray
    yedges: np.ndarray
    source_identity: tuple[tuple[str, str], ...]
    x_column: int
    y_column: int
    bins: int
    temperature_K: float | None


class FELSurfaceRegistry:
    def __init__(self) -> None:
        self._entries: dict[tuple[Any, ...], FELSurfaceData] = {}
        self.requests = 0
        self.actual_computations = 0
        self.cache_hits = 0

    def surface(
        self, x: Any, y: Any, *, source: Path,
        x_column: int, y_column: int, bins: int,
        temperature_K: float | None,
        second_source: Path | None = None,
    ) -> FELSurfaceData:
        from .energy_landscape import boltzmann_free_energy

        self.requests += 1
        sources = (Path(source),) + ((Path(second_source),) if second_source is not None else ())
        identities = tuple(
            (str(path.resolve()), exact_sha256(path)) for path in sources
        )
        coordinate_identity = tuple(
            (tuple(values.shape), hashlib.sha256(values.tobytes()).hexdigest())
            for values in (np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64))
        )
        key = (identities, int(x_column), int(y_column), int(bins),
               None if temperature_K is None else float(temperature_K),
               coordinate_identity)
        cached = self._entries.get(key)
        if cached is not None:
            self.cache_hits += 1
            return cached
        surface, xedges, yedges = boltzmann_free_energy(
            x, y, bins=bins, temperature_K=temperature_K,
        )
        frozen = tuple(np.asarray(value).copy() for value in (surface, xedges, yedges))
        for value in frozen:
            value.flags.writeable = False
        result = FELSurfaceData(
            frozen[0], frozen[1], frozen[2], identities,
            int(x_column), int(y_column), int(bins), temperature_K,
        )
        self.actual_computations += 1
        self._entries[key] = result
        return result


_FEL_REGISTRY: ContextVar[FELSurfaceRegistry | None] = ContextVar(
    "autogmx_fel_surface_registry", default=None,
)


@contextmanager
def fel_surface_scope() -> Iterator[FELSurfaceRegistry]:
    registry = FELSurfaceRegistry()
    token = _FEL_REGISTRY.set(registry)
    try:
        yield registry
    finally:
        _FEL_REGISTRY.reset(token)


def current_fel_surface_registry() -> FELSurfaceRegistry | None:
    return _FEL_REGISTRY.get()


def surface_from_coordinates(
    x: Any, y: Any, *, source: Path, x_column: int, y_column: int,
    bins: int, temperature_K: float | None,
    second_source: Path | None = None,
) -> FELSurfaceData:
    registry = current_fel_surface_registry() or FELSurfaceRegistry()
    return registry.surface(
        x, y, source=source, x_column=x_column, y_column=y_column,
        bins=bins, temperature_K=temperature_K, second_source=second_source,
    )
