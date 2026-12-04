"""File access for append-only workflow logs."""

import os
import time
from pathlib import Path
from typing import TextIO


def open_text_log(path: Path, *, retry_delays=(0.025, 0.05, 0.1, 0.2, 0.4, 0.8)) -> TextIO:
    """Retry a Windows sharing failure at open time, before writing any bytes."""
    for delay in retry_delays:
        try:
            return path.open("a", encoding="utf-8")
        except PermissionError:
            if os.name != "nt":
                raise
            time.sleep(delay)
    return path.open("a", encoding="utf-8")
