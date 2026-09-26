# WSL Miniforge Mirror Fallback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make WSL ligand-environment installation recover automatically when GitHub cannot deliver Miniforge, while preserving fixed SHA256 verification and every existing environment.

**Architecture:** Pin Miniforge `26.3.2-3` and its official Linux installer digests in the download manifest. Keep `installer.wsl_ligand_installer._download_miniforge` as the single acquisition boundary, but make it iterate an ordered official/mirror URL list through the existing verified `Downloader`; the first valid cache or download wins, and aggregate failures provide an exact manual-cache recovery path.

**Tech Stack:** Python 3.10+, urllib-based verified downloader, YAML/JSON-compatible manifest, WSL2, pytest, existing Qt/QProcess project preflight integration.

## Global Constraints

- Fixed version: Miniforge `26.3.2-3`.
- Download order: validated `<prefix>/downloads` cache, GitHub official version URL, then USTC `LatestRelease` HTTPS mirror.
- Linux x86_64 installer SHA256: `848194851a98903134187fbb4ab50efe87b003e0c0f808f97644b7524a62bf2c`.
- Linux aarch64 installer SHA256: `2c113a69297e612b01ca0f320c22a3107a11f2ab9b573d79ac868a175945ce29`.
- Every source uses the same manifest-pinned SHA256; no runtime checksum replacement is allowed.
- Keep HTTPS/TLS enforcement, retry, Range resume, proxy handling, and secret redaction in `installer/downloader.py` unchanged.
- Do not bundle the approximately 100 MiB Miniforge installer in the normal source ZIP.
- Do not reinstall a healthy GROMACS, Windows Python, analysis environment, or verified 24-hour WSL ligand environment.
- Do not change force fields, ligand charges, MD parameters, analysis settings, or user project results.
- External commands remain argument arrays; do not add `shell=True`.
- The source directory is not a Git repository; replace commit steps with explicit test/report checkpoints.

---

### Task 1: Pin the current Miniforge assets and mirror metadata

**Files:**
- Modify: `config/download_manifest.yaml:31-42`
- Create: `tests/test_wsl_miniforge_mirror_v0544.py`

**Interfaces:**
- Consumes: `installer.manifest.load_manifest() -> dict[str, Any]`.
- Produces: `artifacts.miniforge` with `version`, `base_url`, `fallback_base_urls`, `assets`, `sha256`, and `checksum_policy`.

- [ ] **Step 1: Cross-check the two installer digests before editing**

Read these four small checksum assets and confirm each official/mirror pair contains the digest in Global Constraints:

```text
https://github.com/conda-forge/miniforge/releases/download/26.3.2-3/Miniforge3-26.3.2-3-Linux-x86_64.sh.sha256
https://mirrors.ustc.edu.cn/github-release/conda-forge/miniforge/LatestRelease/Miniforge3-26.3.2-3-Linux-x86_64.sh.sha256
https://github.com/conda-forge/miniforge/releases/download/26.3.2-3/Miniforge3-26.3.2-3-Linux-aarch64.sh.sha256
https://mirrors.ustc.edu.cn/github-release/conda-forge/miniforge/LatestRelease/Miniforge3-26.3.2-3-Linux-aarch64.sh.sha256
```

Expected: x86_64 resolves to `848194851a98903134187fbb4ab50efe87b003e0c0f808f97644b7524a62bf2c`; aarch64 resolves to `2c113a69297e612b01ca0f320c22a3107a11f2ab9b573d79ac868a175945ce29`. Stop without editing if either pair differs.

- [ ] **Step 2: Write the failing manifest contract test**

```python
from urllib.parse import urlparse

from installer.manifest import load_manifest


def test_miniforge_manifest_pins_current_assets_and_https_fallback():
    spec = load_manifest()["artifacts"]["miniforge"]
    assert spec["version"] == "26.3.2-3"
    assert spec["assets"] == {
        "linux-64": "Miniforge3-26.3.2-3-Linux-x86_64.sh",
        "linux-aarch64": "Miniforge3-26.3.2-3-Linux-aarch64.sh",
    }
    assert spec["sha256"] == {
        "Miniforge3-26.3.2-3-Linux-x86_64.sh":
            "848194851a98903134187fbb4ab50efe87b003e0c0f808f97644b7524a62bf2c",
        "Miniforge3-26.3.2-3-Linux-aarch64.sh":
            "2c113a69297e612b01ca0f320c22a3107a11f2ab9b573d79ac868a175945ce29",
    }
    urls = [spec["base_url"], *spec["fallback_base_urls"]]
    assert urls == [
        "https://github.com/conda-forge/miniforge/releases/download/26.3.2-3",
        "https://mirrors.ustc.edu.cn/github-release/conda-forge/miniforge/LatestRelease",
    ]
    assert all(urlparse(url).scheme == "https" for url in urls)
```

- [ ] **Step 3: Run the manifest test and verify it fails on `26.3.2-2`**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_wsl_miniforge_mirror_v0544.py::test_miniforge_manifest_pins_current_assets_and_https_fallback -q
```

Expected: FAIL because the existing manifest contains `26.3.2-2` and no `fallback_base_urls`.

- [ ] **Step 4: Update the manifest with the exact pinned values**

```yaml
    miniforge:
      version: "26.3.2-3"
      base_url: "https://github.com/conda-forge/miniforge/releases/download/26.3.2-3"
      fallback_base_urls:
        - "https://mirrors.ustc.edu.cn/github-release/conda-forge/miniforge/LatestRelease"
      assets:
        linux-64: "Miniforge3-26.3.2-3-Linux-x86_64.sh"
        linux-aarch64: "Miniforge3-26.3.2-3-Linux-aarch64.sh"
      sha256:
        Miniforge3-26.3.2-3-Linux-x86_64.sh: "848194851a98903134187fbb4ab50efe87b003e0c0f808f97644b7524a62bf2c"
        Miniforge3-26.3.2-3-Linux-aarch64.sh: "2c113a69297e612b01ca0f320c22a3107a11f2ab9b573d79ac868a175945ce29"
      checksum_policy: "Pinned SHA256 values are from the official Miniforge 26.3.2-3 GitHub release digest fields and were cross-checked against the USTC mirror .sha256 files."
```

- [ ] **Step 5: Run the manifest test and verify it passes**

Run the command from Step 3.

Expected: PASS.

- [ ] **Step 6: Record the checkpoint**

Because Git commits are unavailable, record the passing command and exact digest evidence in `PYTHON_TEST_REPORT_V0544.md` during Task 4.

---

### Task 2: Add ordered verified fallback at the WSL acquisition boundary

**Files:**
- Modify: `installer/wsl_ligand_installer.py:154-174`
- Modify: `tests/test_wsl_miniforge_mirror_v0544.py`

**Interfaces:**
- Consumes: `Downloader.download(url: str, filename: str, expected_sha256: str) -> Path` and the manifest shape from Task 1.
- Produces: unchanged `_download_miniforge(prefix: Path, architecture: str, *, proxy: str | None, downloader: Downloader | None) -> Path` with ordered multi-source behavior.

- [ ] **Step 1: Add a recording fake downloader to the test file**

```python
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
```

- [ ] **Step 2: Write the failing official-first and mirror-fallback tests**

```python
def test_miniforge_download_stops_after_official_success(tmp_path):
    output = tmp_path / "official.sh"
    fake = RecordingDownloader(output)
    result = _download_miniforge(tmp_path, "x86_64", proxy=None, downloader=fake)
    assert result == output
    assert [url for url, _asset, _digest in fake.calls] == [
        "https://github.com/conda-forge/miniforge/releases/download/26.3.2-3/"
        "Miniforge3-26.3.2-3-Linux-x86_64.sh"
    ]


def test_miniforge_download_falls_back_to_ustc_after_github_timeout(tmp_path):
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
    assert {digest for _url, _asset, digest in fake.calls} == {
        "848194851a98903134187fbb4ab50efe87b003e0c0f808f97644b7524a62bf2c"
    }
```

- [ ] **Step 3: Write the failing aggregate-error and aarch64 tests**

```python
def test_miniforge_download_reports_every_source_and_manual_cache_path(tmp_path):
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


def test_miniforge_download_selects_pinned_aarch64_asset(tmp_path):
    fake = RecordingDownloader(tmp_path / "arm.sh")
    _download_miniforge(tmp_path, "aarch64", proxy=None, downloader=fake)
    _url, asset, digest = fake.calls[0]
    assert asset == "Miniforge3-26.3.2-3-Linux-aarch64.sh"
    assert digest == "2c113a69297e612b01ca0f320c22a3107a11f2ab9b573d79ac868a175945ce29"
```

- [ ] **Step 4: Run the four fallback tests and verify the current single-source code fails**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_wsl_miniforge_mirror_v0544.py -q
```

Expected: the manifest test passes; fallback and aggregate-error tests fail because `_download_miniforge` currently calls only `base_url`.

- [ ] **Step 5: Implement URL deduplication, stable source labels, logging, and aggregate errors**

Add `logging` and `urllib.parse`, define the module logger, and replace the final single download with this minimal loop:

```python
LOG = logging.getLogger("autogmx.installer")


def _miniforge_source_name(url: str, index: int) -> str:
    host = urllib.parse.urlparse(url).netloc.casefold()
    if host == "github.com":
        return "GitHub 官方源"
    if host == "mirrors.ustc.edu.cn":
        return "USTC 镜像"
    return f"HTTPS 备用源 {index + 1}"
```

Inside `_download_miniforge`, after selecting `asset`, `expected`, and `fetcher`:

```python
    raw_bases = [str(spec["base_url"]), *map(str, spec.get("fallback_base_urls") or [])]
    base_urls = list(dict.fromkeys(url.rstrip("/") for url in raw_bases if url.strip()))
    errors: list[str] = []
    for index, base_url in enumerate(base_urls):
        source_name = _miniforge_source_name(base_url, index)
        url = f"{base_url}/{asset}"
        LOG.info("下载 WSL Miniforge：来源=%s；资产=%s", source_name, asset)
        try:
            result = fetcher.download(url, asset, expected)
        except InstallerError as exc:
            errors.append(f"{source_name}: {exc}")
            LOG.warning("WSL Miniforge 来源失败：%s：%s", source_name, exc)
            continue
        LOG.info("WSL Miniforge 已通过 SHA256 校验：来源=%s；文件=%s", source_name, result)
        return result
    cache_dir = prefix / "downloads"
    raise InstallerError(
        "所有 WSL Miniforge 下载来源均失败；"
        + "；".join(errors)
        + f"。可将官方文件 {asset} 放入 {cache_dir} 后重试，程序会先校验固定 SHA256。"
    )
```

Keep the existing unsupported-architecture and missing-manifest failures unchanged.

- [ ] **Step 6: Run the fallback tests and verify they pass**

Run the command from Step 4.

Expected: all tests in `test_wsl_miniforge_mirror_v0544.py` PASS.

- [ ] **Step 7: Record the checkpoint**

Record the passing fallback test count and command in `PYTHON_TEST_REPORT_V0544.md` during Task 4.

---

### Task 3: Prove cache reuse, checksum rejection, and project-preflight compatibility

**Files:**
- Modify: `tests/test_wsl_miniforge_mirror_v0544.py`
- Test: `tests/test_installer.py`
- Test: `tests/test_project_environment_preflight_v0542.py`
- Test: `tests/test_installer_ui_compat_v0519.py`

**Interfaces:**
- Consumes: implemented `_download_miniforge` and real `Downloader` cache semantics.
- Produces: regression evidence that mirror fallback cannot bypass SHA256 and does not change the project preflight controller.

- [ ] **Step 1: Add a real-downloader cache test with a small manifest fixture**

```python
class NeverOpenNetwork:
    def open(self, _request, timeout=None):
        raise AssertionError("network must not be used")


def test_miniforge_valid_cache_avoids_all_network_calls(tmp_path, monkeypatch):
    payload = b"verified installer fixture"
    asset = "Miniforge3-test-Linux-x86_64.sh"
    digest = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(wsl_ligand_installer, "load_manifest", lambda: {
        "artifacts": {"miniforge": {
            "version": "test",
            "base_url": "https://github.com/example/test",
            "fallback_base_urls": ["https://mirrors.ustc.edu.cn/example/test"],
            "assets": {"linux-64": asset},
            "sha256": {asset: digest},
        }}
    })
    cache = tmp_path / "downloads"
    cache.mkdir()
    cached = cache / asset
    cached.write_bytes(payload)
    downloader = Downloader(cache)
    downloader.opener = NeverOpenNetwork()
    assert _download_miniforge(
        tmp_path, "x86_64", proxy=None, downloader=downloader,
    ) == cached
```

- [ ] **Step 2: Add a checksum-mismatch mirror rejection test**

```python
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


def test_miniforge_checksum_mismatch_rejects_official_and_mirror(tmp_path, monkeypatch):
    asset = "Miniforge3-test-Linux-x86_64.sh"
    expected = hashlib.sha256(b"expected installer bytes").hexdigest()
    monkeypatch.setattr(wsl_ligand_installer, "load_manifest", lambda: {
        "artifacts": {"miniforge": {
            "version": "test",
            "base_url": "https://github.com/example/test",
            "fallback_base_urls": ["https://mirrors.ustc.edu.cn/example/test"],
            "assets": {"linux-64": asset},
            "sha256": {asset: expected},
        }}
    })
    downloader = Downloader(tmp_path / "downloads", retries=1)
    downloader.opener = WrongBytesOpener()
    with pytest.raises(InstallerError) as raised:
        _download_miniforge(tmp_path, "x86_64", proxy=None, downloader=downloader)
    assert not (tmp_path / "downloads" / asset).exists()
    assert "GitHub 官方源" in str(raised.value)
    assert "USTC 镜像" in str(raised.value)
    assert "SHA256" in str(raised.value)
```

- [ ] **Step 3: Run the complete v0.5.44 downloader test file**

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_wsl_miniforge_mirror_v0544.py -q
```

Expected: PASS, including no-network cache reuse and checksum rejection.

- [ ] **Step 4: Run existing installer and project-preflight regressions**

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_installer.py tests/test_project_environment_preflight_v0542.py tests/test_installer_ui_compat_v0519.py -q
```

Expected: PASS; project-required environment detection, user confirmation, one-click install, and install-success preflight continuation remain intact.

- [ ] **Step 5: Compile the touched packages**

```powershell
& '.\.test-venv\Scripts\python.exe' -m compileall -q installer app install.py
```

Expected: exit code 0.

---

### Task 4: Version, documentation, complete verification, and delivery

**Files:**
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `app/__init__.py`
- Modify: `workflow/__init__.py`
- Modify: `install.py`
- Modify: `docker-compose.yml`
- Modify: `packaging/installer.iss`
- Modify: `packaging/installer.nsi`
- Modify: `README.md`
- Modify: `INSTALLATION.md`
- Modify: `USER_GUIDE.md`
- Modify: `MODIFICATION_NOTES.md`
- Modify: `packaging/build_release_archives.py`
- Create: `MODIFIED_FILES_V0544.md`
- Create: `PYTHON_TEST_REPORT_V0544.md`

**Interfaces:**
- Consumes: the verified v0.5.44 source tree and release builder.
- Produces: exactly `AutoGMX-Source-v0.5.44.zip` and `AutoGMX-Source-v0.5.44.zip.sha256` in a clean delivery directory.

- [ ] **Step 1: Update all active version sources to `0.5.44`**

Change current metadata from `0.5.43` to `0.5.44` in the files listed above. Keep headings and reports for historical releases unchanged. Audit with:

```powershell
rg -n --glob '!docs/superpowers/**' --glob '!tests/**' --glob '!MODIFIED_FILES_V0543.md' --glob '!PYTHON_TEST_REPORT_V0543.md' --glob '!dist/**' '0\.5\.43' .
```

Expected: only clearly historical release notes remain.

- [ ] **Step 2: Add current user instructions**

Document this exact behavior:

```text
AutoGMX 先复用 <runtime>\downloads 中 SHA256 正确的 Miniforge 安装器；
没有缓存时依次尝试 GitHub 官方源和 USTC HTTPS 镜像。
无论来源，安装器都必须匹配 AutoGMX 固定的官方 SHA256。
若全部来源失败，把错误中指定的同名官方 .sh 文件放入该 downloads 目录后重试。
```

Do not describe `do_dssp` as required on GROMACS 2025; retain the existing `gmx dssp` compatibility explanation.

- [ ] **Step 3: Write exact modification and test reports**

`MODIFIED_FILES_V0544.md` must list the manifest, WSL installer, new tests, version/docs, and packaging metadata. `PYTHON_TEST_REPORT_V0544.md` must include:

- four checksum URLs and both verified digests;
- focused mirror/cache/security test counts;
- installer/preflight regression counts;
- compileall result;
- final full-suite count and duration;
- confirmation that no live user environment was modified.

Add both report filenames to `SOURCE_FILES` in `packaging/build_release_archives.py`.

- [ ] **Step 4: Run release metadata tests**

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_installer_layer_v055.py tests/test_deploy_layer_v055.py tests/test_one_step_launcher_v055.py tests/test_packaging_fusion_v055.py -q
```

Expected: PASS.

- [ ] **Step 5: Run the complete test suite**

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest -q
```

Expected: no failures and no skipped mirror/security regression.

- [ ] **Step 6: Build the source archive**

```powershell
& '.\.test-venv\Scripts\python.exe' packaging\build_release_archives.py --source-only
```

Expected: `dist/AutoGMX-Source-v0.5.44.zip` plus its `.sha256` file, and internal `verify_source_archive` success.

- [ ] **Step 7: Create and verify the clean delivery directory**

Create `AutoGMX-v0.5.44-release` beside the source directory and copy only the ZIP and checksum into it. Re-open the ZIP and assert it contains:

```text
AutoGMX-Source-v0.5.44/config/download_manifest.yaml
AutoGMX-Source-v0.5.44/installer/wsl_ligand_installer.py
AutoGMX-Source-v0.5.44/tests/test_wsl_miniforge_mirror_v0544.py
AutoGMX-Source-v0.5.44/MODIFIED_FILES_V0544.md
AutoGMX-Source-v0.5.44/PYTHON_TEST_REPORT_V0544.md
```

Assert it excludes `.test-venv`, `.pytest_cache`, `__pycache__`, `*.pyc`, `dist`, `runtime`, `md_project`, old ZIP/SHA files, and diagnostic RAR contents. Independently recompute SHA256 and require the delivery directory to contain exactly two files.
