"""One retained live surface with explicit automation/human ownership."""

from pathlib import Path

from escalation.errors import (
    AutomationControlError,
    HumanControlError,
    IllegalControlTransitionError,
)
from escalation.models import ControlState, OwnershipTransition
from surface.base import Surface
from surface.locators import SurfaceTarget
from surface.models import (
    InteractionResult,
    NavigationResult,
    ReadResult,
    ScreenshotResult,
    SurfaceObservation,
    WaitResult,
)


_ALLOWED_TRANSITIONS: dict[ControlState, frozenset[ControlState]] = {
    ControlState.AUTOMATION: frozenset(
        {
            ControlState.PAUSED_FOR_HUMAN,
            ControlState.COMPLETED,
            ControlState.ABORTED,
        }
    ),
    ControlState.PAUSED_FOR_HUMAN: frozenset(
        {ControlState.HUMAN, ControlState.ABORTED}
    ),
    ControlState.HUMAN: frozenset(
        {
            ControlState.RETURNING_TO_AUTOMATION,
            ControlState.COMPLETED,
            ControlState.ABORTED,
        }
    ),
    ControlState.RETURNING_TO_AUTOMATION: frozenset(
        {
            ControlState.AUTOMATION,
            ControlState.PAUSED_FOR_HUMAN,
            ControlState.ABORTED,
        }
    ),
    ControlState.COMPLETED: frozenset(),
    ControlState.ABORTED: frozenset(),
}


class HandoffSession:
    """Own a single Surface object for the entire run and guard its callers."""

    def __init__(self, surface: Surface) -> None:
        self.live_surface = surface
        self.state = ControlState.AUTOMATION
        self.transitions: list[OwnershipTransition] = []
        self.automation_surface = AutomationOwnedSurface(self)
        self.human_surface = HumanOwnedSurface(self)

    @property
    def session_identity(self) -> str:
        return self.live_surface.session_identity()

    def transition(self, next_state: ControlState) -> OwnershipTransition:
        if next_state not in _ALLOWED_TRANSITIONS[self.state]:
            raise IllegalControlTransitionError(
                f"illegal control transition: {self.state} -> {next_state}"
            )
        transition = OwnershipTransition(from_state=self.state, to_state=next_state)
        self.state = next_state
        self.transitions.append(transition)
        return transition

    def require_automation(self, action: str) -> None:
        if self.state != ControlState.AUTOMATION:
            raise AutomationControlError(
                f"automation cannot {action} while control state is {self.state}"
            )

    def require_human(self, action: str) -> None:
        if self.state != ControlState.HUMAN:
            raise HumanControlError(
                f"human cannot {action} while control state is {self.state}"
            )


class _DelegatingSurface(Surface):
    def __init__(self, session: HandoffSession) -> None:
        self.session = session

    @property
    def _surface(self) -> Surface:
        return self.session.live_surface

    def session_identity(self) -> str:
        return self._surface.session_identity()


class AutomationOwnedSurface(_DelegatingSurface):
    """Surface view that rejects every automation action without ownership."""

    def _guard(self, action: str) -> None:
        self.session.require_automation(action)

    async def start(self) -> None:
        self._guard("start")
        await self._surface.start()

    async def stop(self) -> None:
        # Cleanup must remain possible after abort or failed handoff.
        await self._surface.stop()

    async def navigate(self, url: str) -> NavigationResult:
        self._guard("navigate")
        return await self._surface.navigate(url)

    async def observe(self) -> SurfaceObservation:
        self._guard("observe")
        return await self._surface.observe()

    async def click(self, target: SurfaceTarget) -> InteractionResult:
        self._guard("click")
        return await self._surface.click(target)

    async def fill(self, target: SurfaceTarget, value: str) -> InteractionResult:
        self._guard("fill")
        return await self._surface.fill(target, value)

    async def read(self, target: SurfaceTarget) -> ReadResult:
        self._guard("read")
        return await self._surface.read(target)

    async def wait_for(self, target: SurfaceTarget) -> WaitResult:
        self._guard("wait")
        return await self._surface.wait_for(target)

    async def screenshot(self, path: str | Path) -> ScreenshotResult:
        self._guard("screenshot")
        return await self._surface.screenshot(path)

    async def current_url(self) -> str:
        self._guard("read current URL")
        return await self._surface.current_url()

    async def page_title(self) -> str:
        self._guard("read page title")
        return await self._surface.page_title()


class HumanOwnedSurface(_DelegatingSurface):
    """The same live Surface, callable only during the HUMAN interval."""

    def _guard(self, action: str) -> None:
        self.session.require_human(action)

    async def start(self) -> None:
        raise HumanControlError("human handoff cannot create a browser session")

    async def stop(self) -> None:
        raise HumanControlError("human handoff cannot close the browser session")

    async def navigate(self, url: str) -> NavigationResult:
        self._guard("navigate")
        return await self._surface.navigate(url)

    async def observe(self) -> SurfaceObservation:
        self._guard("observe")
        return await self._surface.observe()

    async def click(self, target: SurfaceTarget) -> InteractionResult:
        self._guard("click")
        return await self._surface.click(target)

    async def fill(self, target: SurfaceTarget, value: str) -> InteractionResult:
        self._guard("fill")
        return await self._surface.fill(target, value)

    async def read(self, target: SurfaceTarget) -> ReadResult:
        self._guard("read")
        return await self._surface.read(target)

    async def wait_for(self, target: SurfaceTarget) -> WaitResult:
        self._guard("wait")
        return await self._surface.wait_for(target)

    async def screenshot(self, path: str | Path) -> ScreenshotResult:
        self._guard("screenshot")
        return await self._surface.screenshot(path)

    async def current_url(self) -> str:
        self._guard("read current URL")
        return await self._surface.current_url()

    async def page_title(self) -> str:
        self._guard("read page title")
        return await self._surface.page_title()
