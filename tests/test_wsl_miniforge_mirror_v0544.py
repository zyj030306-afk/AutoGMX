"""Verified Miniforge mirror fallback for the WSL ligand environment (v0.5.44)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from urllib.parse import urlparse

import pytest

import installer.wsl_ligand_installer as wsl_ligand_installer
from installer.common import InstallerError
from installer.downloader import Downloader
from installer.manifest import load_manifest
from installer.wsl_ligand_installer import _download_miniforge


X86_DIGEST = "848194851a98903134187fbb4ab50efe87b003e0c0f808f97644b7524a62bf2c"
ARM_DIGEST = "2c113a69297e612b01ca0f320c22a3107a11f2ab9b573d79ac868a175945ce29"


class RecordingDownloader:
    def __init__(self, result: Path, failures: dict[str, str] | None = None):
        self.result = result
        self.failures = dict(failures or {})
        self.calls: list[tuple[str, str, str]] = []

    def download(self, url: str, filename: str, expected_sha256: str) -> Path:
        self.calls.append((url, filename, expected_sha256))
        for host, message in self.failures.items():
            if host in url:
                raise InstallerError(message)
        return self.result


class NeverOpenNetwork:
    def open(self, _request, timeout=None):
        raise AssertionError("network must not be used")


class BytesResponse:
    def __init__(self, url: str, payload: bytes):
        self.url = url
        self.payload = payload
        self.offset = 0
        self.status = 200
        self.headers = {"Content-Length": str(len(payload))}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def geturl(self):
        return self.url

    def read(self, _size=-1):
        if self.offset:
            return b""
        self.offset = len(self.payload)
        return self.payload


class WrongBytesOpener:
    def open(self, request, timeout=None):
        return BytesResponse(request.full_url, b"wrong installer bytes")


def _fixture_manifest(asset: str, digest: str) -> dict:
    return {
        "artifacts": {"miniforge": {
            "version": "test",
            "base_url": "https://github.com/example/test",
            "fallback_base_urls": ["https://mirrors.ustc.edu.cn/example/test"],
            "assets": {"linux-64": asset},
            "sha256": {asset: digest},
        }}
    }


def test_miniforge_manifest_pins_current_assets_and_https_fallback() -> None:
    spec = load_manifest()["artifacts"]["miniforge"]
    assert spec["version"] == "26.3.2-3"
    assert spec["assets"] == {
        "linux-64": "Miniforge3-26.3.2-3-Linux-x86_64.sh",
        "linux-aarch64": "Miniforge3-26.3.2-3-Linux-aarch64.sh",
    }
    assert spec["sha256"] == {
        "Miniforge3-26.3.2-3-Linux-x86_64.sh": X86_DIGEST,
        "Miniforge3-26.3.2-3-Linux-aarch64.sh": ARM_DIGEST,
    }
    urls = [spec["base_url"], *spec["fallback_base_urls"]]
    assert urls == [
        "https://github.com/conda-forge/miniforge/releases/download/26.3.2-3",
        "https://mirrors.ustc.edu.cn/github-release/conda-forge/miniforge/LatestRelease",
    ]
    assert all(urlparse(url).scheme == "https" for url in urls)


def test_miniforge_download_stops_after_official_success(tmp_path: Path) -> None:
    output = tmp_path / "official.sh"
    fake = RecordingDownloader(output)

    result = _download_miniforge(tmp_path, "x86_64", proxy=None, downloader=fake)

    assert result == output
    assert [url for url, _asset, _digest in fake.calls] == [
        "https://github.com/conda-forge/miniforge/releases/download/26.3.2-3/"
        "Miniforge3-26.3.2-3-Linux-x86_64.sh"
    ]


def test_miniforge_download_falls_back_to_ustc_after_github_timeout(
    tmp_path: Path,
) -> None:
    output = tmp_path / "mirror.sh"
    fake = RecordingDownloader(output, {"github.com": "timed out"})

    result = _download_miniforge(tmp_path, "amd64", proxy=None, downloader=fake)

    assert result == output
    assert [url for url, _asset, _digest in fake.calls] == [
        "https://github.com/conda-forge/miniforge/releases/download/26.3.2-3/"
        "Miniforge3-26.3.2-3-Linux-x86_64.sh",
        "https://mirrors.ustc.edu.cn/github-release/conda-forge/miniforge/LatestRelease/"
        "Miniforge3-26.3.2-3-Linux-x86_64.sh",
    ]
    assert {digest for _url, _asset, digest in fake.calls} == {X86_DIGEST}


def test_miniforge_download_reports_every_source_and_manual_cache_path(
    tmp_path: Path,
) -> None:
    fake = RecordingDownloader(
        tmp_path / "unused.sh",
        {"github.com": "official timeout", "mirrors.ustc.edu.cn": "mirror timeout"},
    )

    with pytest.raises(InstallerError) as raised:
        _download_miniforge(tmp_path, "x86_64", proxy=None, downloader=fake)

    message = str(raised.value)
    assert "GitHub 官方源" in message
    assert "USTC 镜像" in message
    assert "Miniforge3-26.3.2-3-Linux-x86_64.sh" in message
    assert str(tmp_path / "downloads") in message
    assert "SHA256" in message


def test_miniforge_download_selects_pinned_aarch64_asset(tmp_path: Path) -> None:
    fake = RecordingDownloader(tmp_path / "arm.sh")

    _download_miniforge(tmp_path, "aarch64", proxy=None, downloader=fake)

    _url, asset, digest = fake.calls[0]
    assert asset == "Miniforge3-26.3.2-3-Linux-aarch64.sh"
    assert digest == ARM_DIGEST


def test_miniforge_valid_cache_avoids_all_network_calls(
    tmp_path: Path, monkeypatch, caplog,
) -> None:
    payload = b"verified installer fixture"
    asset = "Miniforge3-test-Linux-x86_64.sh"
    digest = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(
        wsl_ligand_installer, "load_manifest",
        lambda: _fixture_manifest(asset, digest),
    )
    cache = tmp_path / "downloads"
    cache.mkdir()
    cached = cache / asset
    cached.write_bytes(payload)
    downloader = Downloader(cache)
    downloader.opener = NeverOpenNetwork()

    with caplog.at_level("INFO", logger="autogmx.installer"):
        result = _download_miniforge(
            tmp_path, "x86_64", proxy=None, downloader=downloader,
        )

    assert result == cached
    assert "复用已通过 SHA256 校验的 WSL Miniforge 缓存" in caplog.text


def test_miniforge_checksum_mismatch_rejects_official_and_mirror(
    tmp_path: Path, monkeypatch,
) -> None:
    asset = "Miniforge3-test-Linux-x86_64.sh"
    expected = hashlib.sha256(b"expected installer bytes").hexdigest()
    monkeypatch.setattr(
        wsl_ligand_installer, "load_manifest",
        lambda: _fixture_manifest(asset, expected),
    )
    downloader = Downloader(tmp_path / "downloads", retries=1)
    downloader.opener = WrongBytesOpener()

    with pytest.raises(InstallerError) as raised:
        _download_miniforge(tmp_path, "x86_64", proxy=None, downloader=downloader)

    assert not (tmp_path / "downloads" / asset).exists()
    assert "GitHub 官方源" in str(raised.value)
    assert "USTC 镜像" in str(raised.value)
    assert "SHA256" in str(raised.value)
