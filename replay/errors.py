"""Typed deterministic-replay failures with bounded technical context."""

from dataclasses import dataclass

from capability.models import OutputExtraction
from surface.errors import SurfaceError


class ReplayError(RuntimeError):
    """Base class for failures owned by the replay layer."""


class ReplayValidationError(ReplayError):
    """The invocation does not satisfy the capability input contract."""


@dataclass(frozen=True)
class ReplayExtractionContext:
    output: str
    operation: str
    message: str


class ReplayExtractionError(ReplayError):
    """A declared output could not be extracted deterministically."""

    def __init__(self, extraction: OutputExtraction, message: str) -> None:
        self.context = ReplayExtractionContext(
            output=extraction.output,
            operation=extraction.operation,
            message=message.strip()[:500],
        )
        super().__init__(
            f"output={self.context.output}, operation={self.context.operation}: "
            f"{self.context.message}"
        )


class ReplayCheckpointError(ReplayError):
    """The capability success checkpoint was not satisfied."""


def safe_surface_error_message(error: SurfaceError) -> str:
    """Return bounded Surface context without form values or browser state."""

    context = error.context
    details = [f"action={context.action}"]
    if context.target:
        details.append(f"target={context.target}")
    if context.timeout_ms is not None:
        details.append(f"timeout_ms={context.timeout_ms}")
    if context.underlying_message:
        details.append(f"detail={context.underlying_message}")
    return ", ".join(details)[:1_000]
