"""Reusable same-session handoff orchestration."""

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from escalation.events import (
    AutomationResumedEvent,
    ControlTransferredEvent,
    HandoffFailureEvent,
    HandoffOutcomeEvent,
    HandoffRequestedEvent,
    HumanAbortedEvent,
    HumanControlActiveEvent,
    HumanIntervalCompletedEvent,
    OwnershipStateChangedEvent,
    PostHandoffObservationEvent,
)
from escalation.models import (
    ControlState,
    HandoffOutcome,
    HandoffOutcomeCode,
    HandoffValidation,
    InterventionRequest,
    OperatorDecision,
)
from escalation.operator import Operator
from escalation.session import HandoffSession
from surface.base import Surface
from surface.models import SurfaceObservation


class EvidenceSink(Protocol):
    def append(self, record: BaseModel) -> None: ...


PostHandoffValidator = Callable[[SurfaceObservation], HandoffValidation]


class HandoffController:
    """Pause automation and transfer one retained surface to one operator."""

    def __init__(self, *, surface: Surface, operator: Operator) -> None:
        self.session = HandoffSession(surface)
        self.operator = operator
        self._evidence: EvidenceSink | None = None

    @property
    def automation_surface(self) -> Surface:
        return self.session.automation_surface

    @property
    def live_surface(self) -> Surface:
        return self.session.live_surface

    def bind_evidence(self, evidence: EvidenceSink) -> None:
        self._evidence = evidence

    def _append(self, event: BaseModel) -> None:
        if self._evidence is not None:
            self._evidence.append(event)

    def _transition(
        self,
        request: InterventionRequest,
        next_state: ControlState,
    ) -> None:
        transition = self.session.transition(next_state)
        self._append(
            OwnershipStateChangedEvent(
                intervention_id=request.intervention_id,
                run_id=request.run_id,
                from_state=transition.from_state,
                to_state=transition.to_state,
                timestamp=transition.timestamp,
            )
        )

    async def handoff(
        self,
        request: InterventionRequest,
        *,
        before_screenshot_path: str | Path,
        after_screenshot_path: str | Path,
        validate: PostHandoffValidator,
    ) -> HandoffOutcome:
        """Run one operator interval and validate before automation resumes."""

        if self.session.state != ControlState.AUTOMATION:
            raise RuntimeError(
                f"handoff requires AUTOMATION ownership, got {self.session.state}"
            )

        identity_before = self.session.session_identity
        url_before = await self.live_surface.current_url()
        self._append(request)
        self._append(
            HandoffRequestedEvent(
                intervention_id=request.intervention_id,
                run_id=request.run_id,
                reason=request.reason_code,
                owner=ControlState.AUTOMATION,
                current_step_id=request.current_step_id,
            )
        )
        self._transition(request, ControlState.PAUSED_FOR_HUMAN)

        try:
            before = await self.live_surface.screenshot(before_screenshot_path)
            self._transition(request, ControlState.HUMAN)
            self._append(
                ControlTransferredEvent(
                    intervention_id=request.intervention_id,
                    run_id=request.run_id,
                    from_owner=ControlState.AUTOMATION,
                    to_owner=ControlState.HUMAN,
                    session_identity=identity_before,
                )
            )
            self._append(
                HumanControlActiveEvent(
                    intervention_id=request.intervention_id,
                    run_id=request.run_id,
                    url_before=url_before,
                    screenshot_before=before.path,
                )
            )
            response = await self.operator.take_control(
                request,
                self.session.human_surface,
            )
            url_after = await self.live_surface.current_url()
            after = await self.live_surface.screenshot(after_screenshot_path)
            identity_after = self.session.session_identity
            self._append(
                HumanIntervalCompletedEvent(
                    intervention_id=request.intervention_id,
                    run_id=request.run_id,
                    decision=response.decision,
                    url_after=url_after,
                    screenshot_after=after.path,
                    navigation_changed=url_after != url_before,
                )
            )

            if response.decision == OperatorDecision.ABORT:
                self._transition(request, ControlState.ABORTED)
                self._append(
                    HumanAbortedEvent(
                        intervention_id=request.intervention_id,
                        run_id=request.run_id,
                        current_url=url_after,
                    )
                )
                return self._outcome(
                    request,
                    HandoffOutcomeCode.HUMAN_ABORTED,
                    "The human operator aborted the run; automation did not resume.",
                    identity_before,
                    url_before,
                    before.path,
                    response.decision,
                    identity_after,
                    url_after,
                    after.path,
                )

            if identity_after != identity_before:
                self._transition(request, ControlState.ABORTED)
                return self._failure_outcome(
                    request,
                    "The browser context/page identity changed during handoff.",
                    identity_before,
                    url_before,
                    before.path,
                    identity_after,
                    url_after,
                    after.path,
                )

            self._transition(request, ControlState.RETURNING_TO_AUTOMATION)
            observation = await self.live_surface.observe()
            validation = validate(observation)
            self._append(
                PostHandoffObservationEvent(
                    intervention_id=request.intervention_id,
                    run_id=request.run_id,
                    current_url=observation.url,
                    resolved=validation.resolved,
                    runtime_state=validation.runtime_state,
                )
            )
            if not validation.resolved:
                self._transition(request, ControlState.PAUSED_FOR_HUMAN)
                return self._outcome(
                    request,
                    HandoffOutcomeCode.ESCALATION_REMAINS_ACTIVE,
                    validation.message,
                    identity_before,
                    url_before,
                    before.path,
                    response.decision,
                    identity_after,
                    url_after,
                    after.path,
                    post_handoff_observed=True,
                    runtime_state_after=validation.runtime_state,
                )

            self._transition(request, ControlState.AUTOMATION)
            self._append(
                ControlTransferredEvent(
                    intervention_id=request.intervention_id,
                    run_id=request.run_id,
                    from_owner=ControlState.HUMAN,
                    to_owner=ControlState.AUTOMATION,
                    session_identity=identity_after,
                )
            )
            self._append(
                AutomationResumedEvent(
                    intervention_id=request.intervention_id,
                    run_id=request.run_id,
                    current_url=observation.url,
                )
            )
            return self._outcome(
                request,
                HandoffOutcomeCode.RESUMED_AFTER_HUMAN,
                validation.message,
                identity_before,
                url_before,
                before.path,
                response.decision,
                identity_after,
                url_after,
                after.path,
                post_handoff_observed=True,
                runtime_state_after=validation.runtime_state,
            )
        except Exception as error:
            if self.session.state not in {ControlState.ABORTED, ControlState.COMPLETED}:
                try:
                    self._transition(request, ControlState.ABORTED)
                except Exception:
                    pass
            return self._failure_outcome(
                request,
                f"same-session handoff failed: {type(error).__name__}",
                identity_before,
                url_before,
                None,
                self.session.session_identity,
                None,
                None,
            )

    def _outcome(
        self,
        request: InterventionRequest,
        code: HandoffOutcomeCode,
        message: str,
        identity_before: str,
        url_before: str,
        screenshot_before: str | None,
        decision: OperatorDecision | None,
        identity_after: str | None,
        url_after: str | None,
        screenshot_after: str | None,
        *,
        post_handoff_observed: bool = False,
        runtime_state_after: str | None = None,
    ) -> HandoffOutcome:
        outcome = HandoffOutcome(
            intervention_id=request.intervention_id,
            run_id=request.run_id,
            code=code,
            message=message,
            operator_decision=decision,
            url_before=url_before,
            url_after=url_after,
            screenshot_before=screenshot_before,
            screenshot_after=screenshot_after,
            session_identity_before=identity_before,
            session_identity_after=identity_after,
            post_handoff_observed=post_handoff_observed,
            runtime_state_after=runtime_state_after,
        )
        self._append(
            HandoffOutcomeEvent(
                intervention_id=request.intervention_id,
                run_id=request.run_id,
                outcome=code,
                message=message,
            )
        )
        return outcome

    def _failure_outcome(
        self,
        request: InterventionRequest,
        message: str,
        identity_before: str,
        url_before: str,
        screenshot_before: str | None,
        identity_after: str | None,
        url_after: str | None,
        screenshot_after: str | None,
    ) -> HandoffOutcome:
        self._append(
            HandoffFailureEvent(
                intervention_id=request.intervention_id,
                run_id=request.run_id,
                message=message,
            )
        )
        return self._outcome(
            request,
            HandoffOutcomeCode.HANDOFF_FAILURE,
            message,
            identity_before,
            url_before,
            screenshot_before,
            None,
            identity_after,
            url_after,
            screenshot_after,
        )
