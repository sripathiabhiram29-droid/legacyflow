"""Finite observe-decide-act coordinator for first-run workflow discovery."""

import asyncio
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from discovery.actions import (
    ActionValidationError,
    application_origin,
    execute_surface_action,
)
from discovery.llm import (
    LLMClient,
    LLMClientError,
    ModelOutputError,
    ModelProviderError,
)
from discovery.models import (
    ActionExecution,
    DiscoveryDecision,
    DiscoveryDecisionRequest,
    DiscoveryGoal,
    DiscoveryResult,
    DiscoveryStatus,
    DiscoveryTranscriptStep,
    EscalateDecision,
    ExecutionStatus,
    FinishDecision,
    ObservationSummary,
    RecentAction,
    TokenUsage,
)
from discovery.stopping import DiscoveryLimits, StuckDetector
from discovery.transcript import DiscoveryTranscriptWriter, StepCallback
from surface.base import Surface
from surface.errors import (
    SurfaceError,
    TargetNotEnabledError,
    TargetNotFoundError,
    TargetNotVisibleError,
)


class DiscoveryAgentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    limits: DiscoveryLimits = Field(default_factory=DiscoveryLimits)
    transcript_path: Path
    final_screenshot_path: Path | None = None


class DiscoveryAgent:
    """Uses an LLM only to discover one workflow through a generic Surface."""

    def __init__(
        self,
        *,
        surface: Surface,
        llm: LLMClient,
        config: DiscoveryAgentConfig,
        on_step: StepCallback | None = None,
    ) -> None:
        self.surface = surface
        self.llm = llm
        self.config = config
        self.transcript = DiscoveryTranscriptWriter(
            config.transcript_path,
            on_step=on_step,
        )
        self._steps_executed = 0
        self._usage = TokenUsage()
        self._model: str | None = None

    async def run(self, goal: DiscoveryGoal) -> DiscoveryResult:
        self.transcript.reset()
        self._steps_executed = 0
        self._usage = TokenUsage()
        self._model = None
        started = False
        result: DiscoveryResult

        try:
            async with asyncio.timeout(
                self.config.limits.overall_timeout_seconds
            ):
                await self.surface.start()
                started = True
                await self.surface.navigate(str(goal.target_url))
                result = await self._discovery_loop(goal)
        except TimeoutError:
            result = await self._result(
                goal,
                status=DiscoveryStatus.TIMEOUT,
                reason="Overall discovery timeout reached",
            )
        except SurfaceError as exc:
            result = await self._result(
                goal,
                status=DiscoveryStatus.SURFACE_FAILURE,
                reason=f"Technical surface failure ({type(exc).__name__})",
            )
        except LLMClientError as exc:
            result = await self._result(
                goal,
                status=DiscoveryStatus.MODEL_FAILURE,
                reason=f"Model failure ({type(exc).__name__}): {exc}",
            )

        stop_error: SurfaceError | None = None
        if started:
            try:
                await self.surface.stop()
            except SurfaceError as exc:
                stop_error = exc
        if stop_error is not None:
            result = result.model_copy(
                update={
                    "status": DiscoveryStatus.SURFACE_FAILURE,
                    "reason": (
                        "Browser resource teardown failed "
                        f"({type(stop_error).__name__})"
                    ),
                }
            )
        return result

    async def _discovery_loop(self, goal: DiscoveryGoal) -> DiscoveryResult:
        limits = self.config.limits
        stuck = StuckDetector(limits)
        recent_history: list[RecentAction] = []
        invalid_decisions = 0
        allowed_origin = application_origin(str(goal.target_url))

        for step_number in range(1, limits.max_steps + 1):
            observation = ObservationSummary.from_surface(
                await self.surface.observe()
            )
            if step_number > 1 and stuck.observe(observation):
                return await self._result(
                    goal,
                    status=DiscoveryStatus.STUCK,
                    reason="Observation did not change after several decisions",
                )
            if step_number == 1:
                stuck.observe(observation)

            request = DiscoveryDecisionRequest(
                goal=goal,
                step=step_number,
                application_origin=allowed_origin,
                observation=observation,
                recent_history=tuple(
                    recent_history[-limits.recent_history_limit :]
                ),
            )
            self._steps_executed = step_number

            try:
                model_result = await self.llm.decide(request)
            except ModelOutputError:
                invalid_decisions += 1
                execution = ActionExecution(
                    status=ExecutionStatus.FAILED,
                    error_type="ModelOutputError",
                    error_message="Model decision failed strict validation",
                )
                self._record_step(
                    step_number,
                    observation,
                    execution=execution,
                    model_error="Model decision failed strict validation",
                )
                recent_history.append(
                    RecentAction(
                        step=step_number,
                        action="invalid",
                        reason="Model decision failed strict validation",
                        status=ExecutionStatus.FAILED,
                        error_type="ModelOutputError",
                    )
                )
                if invalid_decisions >= limits.invalid_decision_limit:
                    return await self._result(
                        goal,
                        status=DiscoveryStatus.MODEL_FAILURE,
                        reason="Repeated invalid model decisions",
                    )
                continue
            except ModelProviderError as exc:
                provider_error = str(exc)
                if exc.details is not None:
                    self._model = exc.details.model
                execution = ActionExecution(
                    status=ExecutionStatus.FAILED,
                    error_type=type(exc).__name__,
                    error_message=provider_error,
                )
                self._record_step(
                    step_number,
                    observation,
                    execution=execution,
                    model_error=provider_error,
                )
                return await self._result(
                    goal,
                    status=DiscoveryStatus.MODEL_FAILURE,
                    reason=(
                        f"Model failure ({type(exc).__name__}): "
                        f"{provider_error}"
                    ),
                )

            invalid_decisions = 0
            decision = model_result.decision
            self._model = model_result.model
            self._usage = self._usage.plus(model_result.usage)

            if isinstance(decision, FinishDecision):
                screenshot_path: str | None = None
                if self.config.final_screenshot_path is not None:
                    screenshot = await self.surface.screenshot(
                        self.config.final_screenshot_path
                    )
                    screenshot_path = screenshot.path
                execution = ActionExecution(
                    status=ExecutionStatus.SUCCESS,
                    resulting_url=await self.surface.current_url(),
                )
                self._record_step(
                    step_number,
                    observation,
                    decision=decision,
                    execution=execution,
                )
                return await self._result(
                    goal,
                    status=DiscoveryStatus.SUCCESS,
                    reason=decision.reason,
                    outputs=decision.output_mapping(),
                    screenshot_path=screenshot_path,
                )

            if isinstance(decision, EscalateDecision):
                execution = ActionExecution(
                    status=ExecutionStatus.SKIPPED,
                    resulting_url=await self.surface.current_url(),
                )
                self._record_step(
                    step_number,
                    observation,
                    decision=decision,
                    execution=execution,
                )
                return await self._result(
                    goal,
                    status=DiscoveryStatus.STUCK,
                    reason=f"Model requested escalation: {decision.reason}",
                )

            try:
                execution = await execute_surface_action(
                    self.surface,
                    decision,
                    allowed_origin=allowed_origin,
                )
            except (
                ActionValidationError,
                TargetNotFoundError,
                TargetNotVisibleError,
                TargetNotEnabledError,
            ) as exc:
                execution = ActionExecution(
                    status=ExecutionStatus.FAILED,
                    error_type=type(exc).__name__,
                    error_message=str(exc)[:300],
                    resulting_url=await self._safe_current_url(),
                )
                self._record_step(
                    step_number,
                    observation,
                    decision=decision,
                    execution=execution,
                )
                recent_history.append(
                    self._recent_action(step_number, decision, execution)
                )
                if stuck.record_failed_action(decision):
                    return await self._result(
                        goal,
                        status=DiscoveryStatus.STUCK,
                        reason="Repeated unresolved target",
                    )
                continue
            except SurfaceError as exc:
                execution = ActionExecution(
                    status=ExecutionStatus.FAILED,
                    error_type=type(exc).__name__,
                    error_message=str(exc)[:300],
                    resulting_url=await self._safe_current_url(),
                )
                self._record_step(
                    step_number,
                    observation,
                    decision=decision,
                    execution=execution,
                )
                return await self._result(
                    goal,
                    status=DiscoveryStatus.SURFACE_FAILURE,
                    reason=f"Technical surface failure ({type(exc).__name__})",
                )

            stuck.record_success()
            self._record_step(
                step_number,
                observation,
                decision=decision,
                execution=execution,
            )
            recent_history.append(
                self._recent_action(step_number, decision, execution)
            )

        return await self._result(
            goal,
            status=DiscoveryStatus.STUCK,
            reason=f"Maximum step limit reached ({limits.max_steps})",
        )

    def _record_step(
        self,
        step_number: int,
        observation: ObservationSummary,
        *,
        execution: ActionExecution,
        decision: DiscoveryDecision | None = None,
        model_error: str | None = None,
    ) -> None:
        self.transcript.append(
            DiscoveryTranscriptStep(
                step=step_number,
                observation_summary=observation,
                decision=decision,
                execution=execution,
                model_error=model_error,
            )
        )

    @staticmethod
    def _recent_action(
        step_number: int,
        decision: DiscoveryDecision,
        execution: ActionExecution,
    ) -> RecentAction:
        return RecentAction(
            step=step_number,
            action=decision.action,
            reason=decision.reason,
            status=execution.status,
            locator_used=execution.locator_used,
            read_text=execution.read_text,
            error_type=execution.error_type,
        )

    async def _safe_current_url(self) -> str | None:
        try:
            return await self.surface.current_url()
        except SurfaceError:
            return None

    async def _result(
        self,
        goal: DiscoveryGoal,
        *,
        status: DiscoveryStatus,
        reason: str,
        outputs: dict[str, str] | None = None,
        screenshot_path: str | None = None,
    ) -> DiscoveryResult:
        return DiscoveryResult(
            status=status,
            goal=goal.goal,
            steps_executed=self._steps_executed,
            outputs=outputs or {},
            transcript_path=str(self.transcript.path),
            final_url=await self._safe_current_url(),
            reason=reason,
            model=self._model,
            usage=self._usage,
            screenshot_path=screenshot_path,
        )
