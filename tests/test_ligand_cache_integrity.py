import json
from dataclasses import replace

import pytest

from workflow.ligand import validate_ligand_files
from workflow.topology import _restore_cached_ligand, _store_cached_ligand
from test_ligand_topology import ITP, GRO


@pytest.fixture
def cached(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "x.itp").write_text(ITP, encoding="utf-8")
    (source / "x.gro").write_text(GRO, encoding="utf-8")
    prepared = validate_ligand_files(source / "x.itp", source / "x.gro", 0)
    cache = tmp_path / "cache-key"
    _store_cached_ligand(cache, prepared)
    output = tmp_path / "output"
    output.mkdir()
    return cache, output, prepared


def test_intact_cache_restores(cached):
    cache, output, _ = cached
    assert _restore_cached_ligand(cache, output, "out", 0) is not None


@pytest.mark.parametrize("filename", ["ligand.itp", "ligand.gro"])
def test_same_charge_modified_cache_is_not_reused(cached, filename):
    cache, output, _ = cached
    path = cache / filename
    path.write_text(path.read_text(encoding="utf-8").replace("0.34", "0.35").replace("0.200", "0.250"), encoding="utf-8")
    assert _restore_cached_ligand(cache, output, "out", 0) is None
    assert not list(output.iterdir())


@pytest.mark.parametrize("record", [None, [], 3, "PASS", {"status": "PASS", "schema_version": 1}])
def test_invalid_or_unverified_manifest_is_cache_miss(cached, record):
    cache, output, _ = cached
    (cache / "result.json").write_text(json.dumps(record), encoding="utf-8")
    assert _restore_cached_ligand(cache, output, "out", 0) is None


def test_manifest_bound_to_cache_entry(cached):
    cache, output, _ = cached
    renamed = cache.with_name("different-key")
    cache.rename(renamed)
    assert _restore_cached_ligand(renamed, output, "out", 0) is None


def test_replacing_cache_does_not_retain_old_prm(cached):
    cache, output, prepared = cached
    prm = prepared.itp.with_suffix(".prm")
    prm.write_text("; old parameters", encoding="utf-8")
    _store_cached_ligand(cache, replace(prepared, prm=prm))
    _store_cached_ligand(cache, prepared)
    restored = _restore_cached_ligand(cache, output, "out", 0)
    assert restored is not None and restored.prm is None


def test_extra_prm_cannot_be_injected(cached):
    cache, output, _ = cached
    (cache / "ligand.prm").write_text("; unrecorded", encoding="utf-8")
    assert _restore_cached_ligand(cache, output, "out", 0) is None


def test_cache_can_move_with_project(cached, tmp_path):
    cache, output, _ = cached
    parent = tmp_path / "relocated"
    parent.mkdir()
    moved = parent / cache.name
    cache.rename(moved)
    assert _restore_cached_ligand(moved, output, "out", 0) is not None


def test_failed_overwrite_cannot_leave_old_success(cached, monkeypatch):
    from workflow import topology
    cache, output, prepared = cached
    def fail_copy(*args, **kwargs):
        raise OSError("simulated disk failure")
    monkeypatch.setattr(topology.shutil, "copy2", fail_copy)
    with pytest.raises(OSError, match="disk failure"):
        _store_cached_ligand(cache, prepared)
    assert not (cache / "result.json").exists()
    assert _restore_cached_ligand(cache, output, "out", 0) is None
