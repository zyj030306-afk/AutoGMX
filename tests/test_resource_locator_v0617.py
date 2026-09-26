from __future__ import annotations

import sys
from pathlib import Path

import pytest

from server.resources import locate_resource


def test_frozen_meipass_resource_lookup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    resource = tmp_path / "bundle_templates"
    resource.mkdir()
    (resource / "example.txt").write_text("ok", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert locate_resource("bundle_templates/example.txt") == resource / "example.txt"


def test_resource_locator_rejects_escape() -> None:
    with pytest.raises(ValueError):
        locate_resource("../outside.txt")
