"""Best-effort, atomic causal traceback evidence for analysis failures."""

from pathlib import Path
import traceback

from .artifact_manifest import atomic_write_bytes


def write_analysis_traceback(output_dir: Path, error: BaseException) -> Path | None:
    """Retain the cause chain without locals; I/O errors cannot mask failure."""
    path = Path(output_dir) / "logs" / "analysis_traceback.log"
    try:
        atomic_write_bytes(path, "".join(traceback.format_exception(error)).encode("utf-8"))
    except (OSError, ValueError):
        # The strict writer also rejects symlink/reparse destinations. Keep
        # that safety refusal without masking the original analysis failure.
        return None
    return path
