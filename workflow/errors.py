"""Domain-specific exceptions with user-facing messages."""


class WorkflowError(RuntimeError):
    """Base class for recoverable workflow failures."""


class ConfigurationError(WorkflowError):
    """Raised when the project configuration is invalid or unsafe."""


class DependencyError(WorkflowError):
    """Raised when a required executable is unavailable."""


class CommandExecutionError(WorkflowError):
    """Raised when an external command exits unsuccessfully."""

    def __init__(self, *args, stop_diagnostics=None):
        super().__init__(*args)
        self.stop_diagnostics = stop_diagnostics


class WorkflowCancelled(WorkflowError):
    """Raised after a user-requested cooperative stop has preserved resumable work."""


class ValidationError(WorkflowError):
    """Raised when molecular structure or generated output validation fails."""
