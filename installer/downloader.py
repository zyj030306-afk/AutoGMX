"""Verified HTTPS downloads with retries, cache and Range resume."""

from __future__ import annotations

import errno
import hashlib
import http.client
import json
import os
import random
import re
import shutil
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from .common import InstallerError, redact

Progress = Callable[[int, Optional[int]], None]


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sha256(path: Path, expected: str) -> str:
    actual = sha256_file(path)
    if actual.lower() != expected.lower().removeprefix("sha256:"):
        raise InstallerError(f"SHA256 校验失败：{path.name}；期望 {expected}，实际 {actual}")
    return actual


class Downloader:
    def __init__(self, cache_dir: Path, *, proxy: str | None = None, retries: int = 3, timeout: int = 30) -> None:
        self.cache_dir = cache_dir.resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.retries = max(1, retries)
        self.timeout = timeout
        handlers: list[urllib.request.BaseHandler] = []
        if proxy:
            parsed_proxy = urllib.parse.urlparse(proxy)
            if parsed_proxy.scheme not in {"http", "https"} or not parsed_proxy.netloc:
                raise InstallerError("HTTPS 代理必须是完整的 http:// 或 https:// 地址")
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        self.opener = urllib.request.build_opener(*handlers)

    @staticmethod
    def _require_https(url: str) -> None:
        if urllib.parse.urlparse(url).scheme != "https":
            raise InstallerError(f"拒绝非 HTTPS 下载：{redact(url)}")

    def fetch_json(self, url: str) -> dict:
        self._require_https(url)
        request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "AutoGMX-Installer/0.3"})
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                self._require_https(getattr(response, "geturl", lambda: url)())
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, json.JSONDecodeError, ssl.SSLError, OSError) as exc:
            raise InstallerError(f"无法读取发布元数据 {redact(url)}: {exc}") from exc

    def download(self, url: str, filename: str, expected_sha256: str, *, progress: Progress | None = None) -> Path:
        self._require_https(url)
        if not isinstance(expected_sha256, str) or not re.fullmatch(r"(?:sha256:)?[0-9a-fA-F]{64}", expected_sha256):
            raise InstallerError(f"下载 {filename} 缺少有效 SHA256；已拒绝未验证下载")
        destination = self.cache_dir / Path(filename).name
        if destination.is_file():
            try:
                verify_sha256(destination, expected_sha256)
                return destination
            except InstallerError:
                destination.unlink()
        partial = destination.with_suffix(destination.suffix + ".part")
        if partial.is_file() and sha256_file(partial) == expected_sha256.lower().removeprefix("sha256:"):
            partial.replace(destination)
            return destination
        last_error: Exception | None = None
        for attempt in range(1, self.retries + 1):
            offset = partial.stat().st_size if partial.exists() else 0
            headers = {"User-Agent": "AutoGMX-Installer/0.3"}
            if offset:
                headers["Range"] = f"bytes={offset}-"
            request = urllib.request.Request(url, headers=headers)
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    self._require_https(getattr(response, "geturl", lambda: url)())
                    reclaimable = 0
                    if offset and response.status != 206:
                        # A server may ignore Range. Keep the previous bytes until
                        # the full response has passed the space check.
                        reclaimable, offset = offset, 0
                    total_header = response.headers.get("Content-Length")
                    total = offset + int(total_header) if total_header and total_header.isdecimal() else None
                    if response.status == 206:
                        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+|\*)", response.headers.get("Content-Range", ""), re.I)
                        if not match or int(match[1]) != offset or int(match[2]) < offset:
                            raise InstallerError("下载服务器返回的续传位置异常，将重新下载。")
                        end = int(match[2]) + 1
                        if total is not None and total != end:
                            raise InstallerError("续传长度与服务器声明不一致。")
                        total = end if match[3] == "*" else int(match[3])
                        if total < end:
                            raise InstallerError("续传范围超过文件大小。")
                    if total is not None and total - offset > shutil.disk_usage(self.cache_dir).free + reclaimable:
                        raise OSError(errno.ENOSPC, "磁盘空间不足")
                    mode = "ab" if offset else "wb"
                    with partial.open(mode) as output:
                        downloaded = offset
                        while chunk := response.read(1024 * 1024):
                            output.write(chunk)
                            downloaded += len(chunk)
                            if progress:
                                progress(downloaded, total)
                        output.flush()
                        os.fsync(output.fileno())
                if total is not None and downloaded < total:
                    raise OSError(f"下载中断，已接收 {downloaded:,} / {total:,} 字节，保留缓存以便续传。")
                verify_sha256(partial, expected_sha256)
                partial.replace(destination)
                return destination
            except (http.client.IncompleteRead, urllib.error.URLError, ssl.SSLError, socket.timeout, OSError, InstallerError) as exc:
                if getattr(exc, "errno", None) == errno.ENOSPC or getattr(exc, "winerror", None) == 112:
                    raise InstallerError(
                        f"下载 {destination.name} 的磁盘空间不足。请清理 {self.cache_dir} 所在磁盘后重试，或更换安装目录。"
                    ) from exc
                last_error = exc
                # Wrong complete content and stale Range offsets must not
                # poison every subsequent retry.
                if isinstance(exc, InstallerError) or (
                    isinstance(exc, urllib.error.HTTPError) and exc.code == 416
                ):
                    partial.unlink(missing_ok=True)
                if attempt < self.retries:
                    time.sleep(min(8.0, (2 ** (attempt - 1)) + random.random()))
        raise InstallerError(f"下载失败 {redact(url)}（重试 {self.retries} 次）：{last_error}")

    def download_github_asset(self, release_api: str, asset_name: str, *, progress: Progress | None = None) -> Path:
        metadata = self.fetch_json(release_api)
        for asset in metadata.get("assets", []):
            if asset.get("name") != asset_name:
                continue
            digest = asset.get("digest")
            url = asset.get("browser_download_url")
            if not digest or not str(digest).startswith("sha256:"):
                raise InstallerError(
                    f"GitHub 发布资产 {asset_name} 未提供 SHA256 digest；请使用带 .sha256 的离线文件，已拒绝继续"
                )
            return self.download(str(url), asset_name, str(digest), progress=progress)
        raise InstallerError(f"发布中不存在资产：{asset_name}")
