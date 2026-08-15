"""Real terminal and deterministic test operators for the same controller."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol

from escalation.models import InterventionRequest, OperatorDecision, OperatorResponse
from escalation.session import HumanOwnedSurface


class Operator(Protocol):
    async def take_control(
        self,
        request: InterventionRequest,
        surface: HumanOwnedSurface,
    ) -> OperatorResponse:
        """Operate the retained live surface, then resume or abort."""


class InteractiveTerminalOperator:
    """Transfer a headed Chromium window to a person at the terminal."""

    async def take_control(
        self,
        request: InterventionRequest,
        surface: HumanOwnedSurface,
    ) -> OperatorResponse:
        del surface  # The person directly controls the existing headed window.
        print("\n" + "=" * 64)
        print("HUMAN INTERVENTION REQUIRED\n")
        print(f"Run: {request.run_id}")
        print(f"Capability: {request.capability_id}")
        print(f"Reason: {request.reason}")
        print(f"Current Step: {request.current_step_id or 'n/a'}")
        print(f"Risk: {request.risk}")
        print("Automation: PAUSED")
        print("Control owner: HUMAN\n")
        print("Use the SAME Chromium window to resolve the condition.")
        print("Press ENTER to return control to automation.")
        print('Type "abort" to terminate the run.')
        print("=" * 64)
        answer = await asyncio.to_thread(input, "> ")
        if answer.strip().lower() == "abort":
            return OperatorResponse(decision=OperatorDecision.ABORT)
        return OperatorResponse(decision=OperatorDecision.RESUME)


ScriptedHumanAction = Callable[[HumanOwnedSurface], Awaitable[None]]


@dataclass
class ScriptedOperator:
    """Deterministic operator that exercises the production handoff path."""

    decision: OperatorDecision = OperatorDecision.RESUME
    action: ScriptedHumanAction | None = None
    requests: list[InterventionRequest] = field(default_factory=list)
    session_identities: list[str] = field(default_factory=list)

    async def take_control(
        self,
        request: InterventionRequest,
        surface: HumanOwnedSurface,
    ) -> OperatorResponse:
        self.requests.append(request)
        self.session_identities.append(surface.session_identity())
        if self.action is not None:
            await self.action(surface)
        return OperatorResponse(decision=self.decision)
