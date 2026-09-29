"""Runtime-only progress and cancellation state for SASA validation."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class SASAValidationRuntimeContext:
    cancel_check: Callable[[], None] | None = None
    progress_callback: Callable[[str, int, int], None] | None = None
    min_emit_seconds: float = 0.75
    cancel_poll_frames: int = 16

    def __post_init__(self) -> None:
        self.min_emit_seconds = max(0.05, float(self.min_emit_seconds))
        self.cancel_poll_frames = max(1, int(self.cancel_poll_frames))
        self._last_emit = 0.0
        self._last_event: tuple[str, int, int] | None = None

    def check_cancelled(self) -> None:
        if callable(self.cancel_check):
            self.cancel_check()

    def report(
        self, stage: str, current: int, total: int, *, force: bool = False,
    ) -> None:
        callback = self.progress_callback
        if not callable(callback):
            return
        now = time.monotonic()
        if not force and (total <= 0 or current < total) and now - self._last_emit < self.min_emit_seconds:
            return
        event = (str(stage), int(current), int(total))
        if event == self._last_event:
            return
        self._last_emit = now
        self._last_event = event
        callback(*event)
