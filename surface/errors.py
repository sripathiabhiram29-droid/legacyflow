"""Typed technical failures raised by surface implementations."""

from dataclasses import asdict, dataclass
from typing import Any

from surface.locators import SurfaceTarget
from surface.models import LocatorBundle, TargetLocator


def _target_summary(target: SurfaceTarget | None) -> str | None:
    if target is None:
        return None
    locator = target.primary if isinstance(target, LocatorBundle) else target
    role = f"/{locator.role}" if locator.role else ""
    return f"{locator.strategy.value}{role}:{locator.value}"


def _safe_underlying_message(message: str | None) -> str | None:
    if not message:
        return None
    first_line = message.strip().splitlines()[0]
    return first_line[:240]


@dataclass(frozen=True)
class SurfaceErrorContext:
    action: str
    target: str | None
    current_url: str | None
    timeout_ms: int | None
    underlying_message: str | None


class SurfaceError(RuntimeError):
    """Base error containing bounded debugging context, never form values."""

    def __init__(
        self,
        *,
        action: str,
        target: SurfaceTarget | None = None,
        current_url: str | None = None,
        timeout_ms: int | None = None,
        underlying_message: str | None = None,
    ) -> None:
        self.context = SurfaceErrorContext(
            action=action,
            target=_target_summary(target),
            current_url=current_url,
            timeout_ms=timeout_ms,
            underlying_message=_safe_underlying_message(underlying_message),
        )
        details = [f"action={self.context.action}"]
        if self.context.target:
            details.append(f"target={self.context.target}")
        if self.context.current_url:
            details.append(f"url={self.context.current_url}")
        if self.context.timeout_ms is not None:
            details.append(f"timeout_ms={self.context.timeout_ms}")
        if self.context.underlying_message:
            details.append(f"detail={self.context.underlying_message}")
        super().__init__(f"{type(self).__name__}({', '.join(details)})")

    def as_dict(self) -> dict[str, Any]:
        return {"error_type": type(self).__name__, **asdict(self.context)}


class SurfaceNavigationError(SurfaceError):
    pass


class TargetNotFoundError(SurfaceError):
    pass


class TargetNotVisibleError(SurfaceError):
    pass


class TargetNotEnabledError(SurfaceError):
    pass


class SurfaceTimeoutError(SurfaceError):
    pass


class SurfaceInteractionError(SurfaceError):
    pass
