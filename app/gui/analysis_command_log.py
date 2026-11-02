"""Bounded, Qt-free presentation tail for analysis commands.log."""

from __future__ import annotations

import json
import os
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class LogLimits:
    read_bytes: int = 256 * 1024
    records: int = 32
    record_bytes: int = 256 * 1024
    message_chars: int = 8 * 1024
    messages: int = 16
    render_chars: int = 64 * 1024

    def __post_init__(self) -> None:
        if any(type(value) is not int or value <= 0 for value in vars(self).values()):
            raise ValueError("log limits must be positive")
        if self.render_chars < 2:
            raise ValueError("render_chars must reserve a line separator")


@dataclass(frozen=True)
class LogFragment:
    message_id: int
    text: str
    begins_message: bool
    ends_message: bool


@dataclass(frozen=True)
class LogTurn:
    fragments: tuple[LogFragment, ...]
    bytes_read: int
    records_scanned: int
    messages_touched: int
    chars_emitted: int
    backlog: bool
    finished: bool
    retry_after_ms: int | None


def normalized_returncode(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("boolean returncode")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value.strip()):
        return int(value.strip())
    raise ValueError("invalid returncode")


_UNREAD_IDENTITY = object()


class CommandLogTail:
    def __init__(
        self, path: Path, *, start_offset: int = 0, limits: LogLimits = LogLimits(),
        initial_identity=_UNREAD_IDENTITY,
    ) -> None:
        if start_offset < 0:
            raise ValueError("start_offset must be nonnegative")
        self.path = Path(path)
        self.limits = limits
        self.phase: Literal["ACTIVE", "DRAINING", "CLOSED"] = "ACTIVE"
        self.offset = start_offset
        self.finish_offset: int | None = None
        self._consumed = start_offset
        self._identity: tuple[int, int] | None = None
        self._block = b""
        self._cursor = 0
        self._partial = bytearray()
        self._skipping = False
        self._record_start = start_offset
        self._pending: list[tuple[int, str, bool, int]] = []
        self._next_id = 1
        self._warning: str | None = None
        self._active_error_warned = False
        self._io_attempts = 0
        self._retry_at = 0.0
        self._terminal = False
        if initial_identity is not _UNREAD_IDENTITY:
            # Recovery preparation already sampled this metadata off-thread.
            # The normal bounded read path still detects replacement/truncation.
            self._identity = initial_identity
            return
        try:
            stat = self.path.stat()
            self._identity = (stat.st_dev, stat.st_ino)
            if stat.st_size < start_offset:
                self._warning = self._source_warning("命令日志已截断")
                self._reset_input(0)
        except FileNotFoundError:
            if start_offset:
                self._warning = self._source_warning("命令日志不存在，旧偏移无法确认")
                self._reset_input(0)
        except OSError:
            self._warning = self._source_warning("命令日志初始身份无法确认")
            self._terminal = True

    @property
    def buffered_bytes(self) -> int:
        return len(self._block) - self._cursor + len(self._partial)

    @property
    def pending_text_chars(self) -> int:
        return sum(len(text) - position for _, text, _, position in self._pending)

    def _source_warning(self, reason: str, offset: int | None = None) -> str:
        return f"{reason}；完整原始日志：{self.path}；字节偏移 {self._record_start if offset is None else offset}"

    def _reset_input(self, offset: int) -> None:
        self.offset = self._consumed = self._record_start = offset
        self._block = b""
        self._cursor = 0
        self._partial.clear()
        self._skipping = False

    def _message(self, body: str, stamp: str, *, hint: bool = False) -> None:
        text = (f"{stamp}  " if stamp else "") + body + "\n"
        self._pending.append((self._next_id, text, hint, 0))
        self._next_id += 1

    def _format_record(self, raw: bytes, stamp: str, start: int) -> list[tuple[str, bool]]:
        try:
            record = json.loads(raw.decode("utf-8"))
            if not isinstance(record, dict):
                raise ValueError("non-object record")
            command = record.get("command")
            if not isinstance(command, list) or any(not isinstance(item, str) for item in command):
                raise ValueError("invalid command")
            code = normalized_returncode(record.get("returncode"))
            timed_out = record.get("timed_out", False)
            if not isinstance(timed_out, bool):
                raise ValueError("invalid timed_out")
            stdout = record.get("stdout")
            stderr = record.get("stderr")
            if stdout is not None and not isinstance(stdout, str):
                raise ValueError("invalid stdout")
            if stderr is not None and not isinstance(stderr, str):
                raise ValueError("invalid stderr")
            # JSON escapes can decode to lone surrogates despite valid raw UTF-8.
            # Reject explicitly before pending text reaches Qt or the UTF-8 writer.
            for value in command:
                value.encode("utf-8", errors="strict")
            for value in (stdout, stderr):
                if value is not None:
                    value.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            return [(self._source_warning("命令记录包含无效 Unicode，未完整展示", start), True)]
        except (UnicodeError, ValueError, TypeError, RecursionError, OverflowError):
            return [(self._source_warning("命令记录格式无效，未完整展示", start), True)]
        status = "超时" if timed_out else (f"退出码 {code}" if code is not None else "退出码未知")
        prefix = f"命令完成（{status}）："
        preview = command[:5]
        summary_length = len(prefix) + sum(map(len, preview)) + max(0, len(preview) - 1)
        if len(command) > 5:
            summary_length += 2
        result: list[tuple[str, bool]] = []
        if summary_length > self.limits.message_chars:
            result.append((self._source_warning(f"命令摘要未完整展示（{status}）", start), True))
        else:
            display = " ".join(preview)
            if len(command) > 5:
                display += " …"
            summary = prefix + display
            result.append((summary, False))
        if code != 0 or timed_out:
            diagnostic = (stderr or stdout or "").strip()
            if diagnostic:
                # Hold only the last twelve lines, even for a record with many short lines.
                lines: deque[tuple[str, int]] = deque(maxlen=12)
                start_index = 0
                for match in re.finditer(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]", diagnostic):
                    length = match.start() - start_index
                    lines.append((diagnostic[start_index:start_index + min(length, self.limits.message_chars)], length))
                    start_index = match.end()
                length = len(diagnostic) - start_index
                lines.append((diagnostic[start_index:start_index + min(length, self.limits.message_chars)], length))
                detail_length = len("命令诊断：\n") + sum(length for _, length in lines) + len(lines) - 1
                if detail_length > self.limits.message_chars:
                    result.append((self._source_warning("命令诊断未完整展示", start), True))
                else:
                    detail = "命令诊断：\n" + "\n".join(line for line, _ in lines)
                    result.append((detail, False))
        return result

    def _complete_record(self, stamp: str) -> None:
        start = self._record_start
        if self._skipping:
            messages = [(self._source_warning("超大命令记录未完整展示", start), True)]
        elif not self._partial.strip():
            messages = []
        else:
            raw = bytes(self._partial)
            if raw.endswith(b"\r"):
                raw = raw[:-1]
            messages = self._format_record(raw, stamp, start)
        self._partial.clear()
        self._skipping = False
        self._record_start = self._consumed
        for body, hint in messages:
            self._message(body, stamp, hint=hint)

    def _handle_io_error(self, now: float, reason: str) -> None:
        if self.phase == "ACTIVE":
            if not self._active_error_warned:
                self._warning = self._source_warning(reason)
                self._active_error_warned = True
            return
        self._io_attempts += 1
        if self._io_attempts >= 3:
            self._warning = self._source_warning(reason + "，无法完整展示")
            self._terminal = True
        else:
            self._retry_at = now + 0.1

    def _read_block(self, now: float, budget: int) -> int:
        try:
            with self.path.open("rb") as handle:
                stat = os.fstat(handle.fileno())
                identity = (stat.st_dev, stat.st_ino)
                if self._identity is None:
                    self._identity = identity
                elif identity != self._identity or stat.st_size < self.offset or (
                    self.phase == "DRAINING" and self.finish_offset is not None
                    and stat.st_size < self.finish_offset
                ):
                    if self.phase == "DRAINING":
                        self._warning = self._source_warning("命令日志已替换或截断，无法完整展示")
                        self._terminal = True
                        return 0
                    self._warning = self._source_warning("命令日志已替换或截断")
                    self._identity = identity
                    self._reset_input(0)
                    return 0
                end = stat.st_size if self.finish_offset is None else self.finish_offset
                available = min(end, stat.st_size) - self.offset
                if available <= 0:
                    if self.phase == "DRAINING" and self.offset < end:
                        self._handle_io_error(now, "命令日志在结束边界前异常结束")
                    return 0
                handle.seek(self.offset)
                data = handle.read(min(budget, available))
                if not data:
                    self._handle_io_error(now, "命令日志读取未前进")
                    return 0
                self._block = data
                self._cursor = 0
                self.offset += len(data)
                self._io_attempts = 0
                self._active_error_warned = False
                return len(data)
        except FileNotFoundError:
            if self.phase == "DRAINING":
                self._warning = self._source_warning("命令日志已消失，无法完整展示")
                self._terminal = True
            elif self._identity is not None:
                self._warning = self._source_warning("命令日志已消失")
                self._identity = None
                self._reset_input(0)
            return 0
        except OSError:
            self._handle_io_error(now, "命令日志读取失败")
            return 0

    def begin_finish(self, *, now: float) -> None:
        if self.phase != "ACTIVE":
            return
        self.phase = "DRAINING"
        if self._terminal:
            return
        try:
            with self.path.open("rb") as handle:
                stat = os.fstat(handle.fileno())
                if self._identity is not None and (
                    (stat.st_dev, stat.st_ino) != self._identity or stat.st_size < self.offset
                ):
                    self._warning = self._source_warning("命令日志在结束时已替换或截断，无法完整展示")
                    self._terminal = True
                    return
                self._identity = (stat.st_dev, stat.st_ino)
                self.finish_offset = stat.st_size
        except FileNotFoundError:
            if self._identity is not None or self.offset:
                self._warning = self._source_warning("命令日志在结束时已消失，无法完整展示")
                self._terminal = True
            self.finish_offset = self.offset
        except OSError:
            self._handle_io_error(now, "命令日志结束边界捕获失败")

    def read_turn(self, *, stamp: str, now: float) -> LogTurn:
        if self.phase == "CLOSED":
            return LogTurn((), 0, 0, 0, 0, False, True, None)
        fragments: list[LogFragment] = []
        touched: set[int] = set()
        read_count = records = chars = 0
        stalled = False
        cap = self.limits.render_chars - 1
        if self.phase == "DRAINING" and self.finish_offset is None and not self._terminal:
            if now >= self._retry_at:
                self.begin_finish_retry(now)
        while True:
            if self._warning is not None and not self._pending:
                warning, self._warning = self._warning, None
                self._message(warning, stamp, hint=True)
            if self._pending:
                message_id, value, hint, position = self._pending[0]
                if message_id not in touched and len(touched) >= self.limits.messages:
                    break
                room = cap - chars
                if room <= 0:
                    break
                remaining = len(value) - position
                if not hint and remaining > cap:
                    replacement = self._source_warning("命令展示消息超过单轮限额，未完整展示")
                    value = (f"{stamp}  " if stamp else "") + replacement + "\n"
                    self._pending[0] = (message_id, value, True, 0)
                    hint, position, remaining = True, 0, len(value)
                if position == 0 and remaining <= cap and remaining > room:
                    break
                length = min(room, remaining)
                part = value[position:position + length]
                fragments.append(LogFragment(message_id, part, position == 0, length == remaining))
                touched.add(message_id)
                chars += length
                if length == remaining:
                    self._pending.pop(0)
                else:
                    self._pending[0] = (message_id, value, hint, position + length)
                continue
            if self._terminal:
                break
            if records >= self.limits.records or len(touched) >= self.limits.messages or chars >= cap:
                break
            if self._cursor >= len(self._block):
                self._block = b""
                self._cursor = 0
                if self.phase == "DRAINING" and self.finish_offset is not None and self.offset >= self.finish_offset:
                    if self._partial or self._skipping:
                        self._message(self._source_warning("尾部记录未完整写入", self._record_start), stamp, hint=True)
                        self._partial.clear()
                        self._skipping = False
                        continue
                    break
                if read_count >= self.limits.read_bytes or now < self._retry_at or (
                    self.phase == "DRAINING" and self.finish_offset is None
                ) or stalled:
                    break
                count = self._read_block(now, self.limits.read_bytes - read_count)
                read_count += count
                if count == 0:
                    stalled = True
                    if self._warning is not None:
                        continue
                    break
            newline = self._block.find(b"\n", self._cursor)
            end = newline if newline >= 0 else len(self._block)
            piece = self._block[self._cursor:end]
            if not self._skipping:
                if len(self._partial) + len(piece) <= self.limits.record_bytes:
                    self._partial.extend(piece)
                else:
                    self._partial.clear()
                    self._skipping = True
            used = end - self._cursor + (newline >= 0)
            self._cursor += used
            self._consumed += used
            if newline >= 0:
                records += 1
                self._complete_record(stamp)
        finished = (
            self.phase == "DRAINING" and not self._pending and self._warning is None
            and (self._terminal or (
                self.finish_offset is not None and self._consumed >= self.finish_offset
                and not self._partial and not self._skipping
            ))
        )
        if finished:
            self.close()
        backlog = not finished and (
            bool(self._pending) or self._warning is not None or self._cursor < len(self._block)
            or (self.phase == "DRAINING" and self.finish_offset is not None and (
                self._consumed < self.finish_offset or bool(self._partial) or self._skipping
            ))
            or (self.phase == "ACTIVE" and read_count == self.limits.read_bytes)
        )
        retry = max(1, int((self._retry_at - now) * 1000 + 0.999)) if now < self._retry_at else None
        return LogTurn(tuple(fragments), read_count, records, len(touched), chars, backlog, finished, retry)

    def begin_finish_retry(self, now: float) -> None:
        try:
            with self.path.open("rb") as handle:
                stat = os.fstat(handle.fileno())
                if self._identity is not None and (stat.st_dev, stat.st_ino) != self._identity:
                    self._warning = self._source_warning("命令日志在结束时已替换，无法完整展示")
                    self._terminal = True
                    return
                if stat.st_size < self.offset:
                    self._warning = self._source_warning("命令日志在结束时已截断，无法完整展示")
                    self._terminal = True
                    return
                self.finish_offset = stat.st_size
                self._identity = (stat.st_dev, stat.st_ino)
                self._io_attempts = 0
        except FileNotFoundError:
            self._warning = self._source_warning("命令日志在结束时已消失，无法完整展示")
            self._terminal = True
        except OSError:
            self._handle_io_error(now, "命令日志结束边界捕获失败")

    def close(self) -> None:
        self.phase = "CLOSED"
        self._block = b""
        self._cursor = 0
        self._partial.clear()
        self._pending.clear()
        self._warning = None
