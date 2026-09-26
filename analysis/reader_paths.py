"""Read-only aliases for native readers that cannot open Windows Unicode paths."""

from contextlib import contextmanager
from pathlib import Path
import os
import shutil
import tempfile


@contextmanager
def native_reader_paths(*paths: Path):
    """Preserve bytes and original paths; remove aliases after the reader closes.

    XDR's narrow fopen on Windows cannot consume UTF-8 paths. Hard links avoid
    copying large trajectories on the same volume; cross-volume reads use a
    temporary byte-for-byte copy. No process-wide cwd change is made.
    """
    resolved = [Path(path).expanduser().resolve() for path in paths]
    if os.name != 'nt' or all(str(path).isascii() for path in resolved):
        yield resolved
        return
    parent = tempfile.gettempdir()
    if not parent.isascii():
        import ctypes
        buffer = ctypes.create_unicode_buffer(32768)
        count = ctypes.windll.kernel32.GetShortPathNameW(parent, buffer, len(buffer))
        if 0 < count < len(buffer):
            parent = buffer.value
    if not parent.isascii():
        raise OSError('Native XDR reader needs an ASCII TEMP directory on Windows')
    with tempfile.TemporaryDirectory(prefix='autogmx-reader-', dir=parent) as directory:
        aliases = []
        for index, path in enumerate(resolved):
            if str(path).isascii():
                aliases.append(path)
                continue
            alias = Path(directory) / f'input-{index}{path.suffix}'
            try:
                os.link(path, alias)
            except OSError:
                shutil.copy2(path, alias)
            aliases.append(alias)
        yield aliases
