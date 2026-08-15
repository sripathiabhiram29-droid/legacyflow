"""Map validated discovery decisions onto the generic Surface contract."""

from urllib.parse import urljoin, urlparse

from discovery.models import (
    ActionExecution,
    ClickDecision,
    DiscoveryDecision,
    ExecutionStatus,
    FillDecision,
    NavigateDecision,
    ReadDecision,
    WaitDecision,
)
from surface.base import Surface


class ActionValidationError(ValueError):
    """A recoverable model-selected action that violates discovery bounds."""


def application_origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _same_origin_url(candidate: str, current_url: str, allowed_origin: str) -> str:
    resolved = urljoin(current_url, candidate)
    if application_origin(resolved) != allowed_origin:
        raise ActionValidationError("Navigation outside the application origin")
    return resolved


async def execute_surface_action(
    surface: Surface,
    decision: DiscoveryDecision,
    *,
    allowed_origin: str,
) -> ActionExecution:
    """Execute one non-terminal typed decision without implementation leakage."""

    if isinstance(decision, NavigateDecision):
        current_url = await surface.current_url()
        result = await surface.navigate(
            _same_origin_url(decision.url, current_url, allowed_origin)
        )
        return ActionExecution(
            status=ExecutionStatus.SUCCESS,
            resulting_url=result.url,
        )

    if isinstance(decision, ClickDecision):
        result = await surface.click(decision.target)
        return ActionExecution(
            status=ExecutionStatus.SUCCESS,
            locator_used=result.resolution,
            resulting_url=result.url,
        )

    if isinstance(decision, FillDecision):
        result = await surface.fill(decision.target, decision.value)
        return ActionExecution(
            status=ExecutionStatus.SUCCESS,
            locator_used=result.resolution,
            resulting_url=result.url,
        )

    if isinstance(decision, ReadDecision):
        result = await surface.read(decision.target)
        return ActionExecution(
            status=ExecutionStatus.SUCCESS,
            locator_used=result.resolution,
            read_text=result.text[:4_000],
            resulting_url=result.url,
        )

    if isinstance(decision, WaitDecision):
        result = await surface.wait_for(decision.target)
        return ActionExecution(
            status=ExecutionStatus.SUCCESS,
            locator_used=result.resolution,
            resulting_url=result.url,
        )

    raise ActionValidationError(
        f"The {decision.action} decision is terminal and cannot be executed"
    )

