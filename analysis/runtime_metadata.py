"""Finite JSON normalization at explicit runtime metadata boundaries only."""

from collections.abc import Mapping
import os
from typing import Any

from .result_model import freeze_json


def normalize_runtime_metadata(value: Any, *, copy: bool = True) -> Any:
    """Validate JSON metadata and normalize runtime paths without coercion.

    Paths retain their existing spelling: no resolving, filesystem access,
    case folding or reinterpretation of their scientific identity occurs.
    With ``copy=False``, unchanged mappings and lists are reused only for this
    serialization operation; the following compaction pass builds the stored
    value. Frozen results and global JSON writers remain strict and independent.
    """
    if isinstance(value, os.PathLike):
        value = os.fspath(value)
        # Bytes paths intentionally reach the same strict leaf rejection.
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise TypeError("JSON object keys must be strings")
        normalized = {key: normalize_runtime_metadata(item, copy=copy)
                      for key, item in value.items()}
        return normalized if copy or any(normalized[key] is not item
                                         for key, item in value.items()) else value
    if isinstance(value, (list, tuple)):
        normalized = [normalize_runtime_metadata(item, copy=copy) for item in value]
        return normalized if copy or isinstance(value, tuple) or any(
            left is not right for left, right in zip(normalized, value)
        ) else value
    return freeze_json(value)
