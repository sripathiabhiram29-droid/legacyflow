"""Execute a capability artifact exactly, with no model decision path."""

import asyncio
from time import monotonic

from capability.models import (
    ClickStep,
    FillStep,
    NavigateStep,
    ReadStep,
    WaitStep,
    RiskClass,
)
from capability.schema import CapabilityArtifact
from policy.engine import PolicyEngine
from policy.models import (
    PolicyActionRequest,
    PolicyDecision,
    PolicyDecisionType,
    PolicySource,
)
from policy.rules import resolve_action_url
from replay.checkpoints import verify_output_available
from replay.errors import (
    ReplayCheckpointError,
    ReplayExtractionError,
    ReplayValidationError,
    safe_surface_error_message,
)
from replay.extraction import extract_output
from replay.models import ReplayExecutorConfig, ReplayInvocation
from replay.results import (
    EvidenceStatus,
    LocatorAttempt,
    ReplayCheckpointEvidence,
    ReplayEvidenceWriter,
    ReplayExtractionEvidence,
    ReplayFailure,
    ReplayResult,
    ReplayStatus,
    ReplayStepEvidence,
)
from replay.validation import resolve_step_value, validate_invocation
from runtime.detector import RuntimeStateDetector
from runtime.models import (
    EscalationCondition,
    EscalationReason,
    RuntimeClassification,
    RuntimeSignal,
    RuntimeStateCode,
    RuntimeStateEvidence,
)
from runtime.outcomes import BusinessOutcome, BusinessOutcomeCode
from runtime.recovery import DeterministicRecoveryPolicy
from surface.base import Surface
from surface.errors import SurfaceError, SurfaceTimeoutError
from surface.models import InteractionResult, LocatorBundle, LocatorResolutionEvidence


def _duration_ms(started_at: float) -> int:
    return max(0, round((monotonic() - started_at) * 1_000))


def _locator_attempts(target: LocatorBundle | None) -> tuple[LocatorAttempt, ...]:
    if target is None:
        return ()
    return tuple(
        LocatorAttempt(fallback_index=index, locator=locator)
        for index, locator in enumerate(target.ordered())
    )


class ReplayExecutor:
    """Replay one validated artifact through one generic Surface session."""

    def __init__(
        self,
        *,
        surface: Surface,
        config: ReplayExecutorConfig,
        detector: RuntimeStateDetector | None = None,
        recovery_policy: DeterministicRecoveryPolicy | None = None,
        policy_engine: PolicyEngine | None = None,
    ) -> None:
        self.surface = surface
        self.config = config
        self.evidence = ReplayEvidenceWriter(config.evidence_path)
        self.detector = detector or RuntimeStateDetector()
        self.recovery_policy = recovery_policy or DeterministicRecoveryPolicy(
            max_attempts=config.recovery_attempt_limit
        )
        self.policy_engine = policy_engine or PolicyEngine()
        self._active_step_id: str | None = None
        self._active_action: str | None = None
        self._active_target: LocatorBundle | None = None
        self._completed_steps = 0
        self._recoveries = []

    async def run(
        self,
        capability: CapabilityArtifact,
        invocation: ReplayInvocation,
    ) -> ReplayResult:
        """Validate first, then execute with finite timeout and guaranteed cleanup."""

        self.evidence.reset()
        self._active_step_id = None
        self._active_action = None
        self._active_target = None
        self._completed_steps = 0
        self._recoveries = []
        try:
            validate_invocation(capability, invocation)
        except ReplayValidationError as error:
            result = self._result(
                capability,
                invocation,
                status=ReplayStatus.VALIDATION_FAILURE,
                failure=ReplayFailure(
                    failure_type=type(error).__name__,
                    message=str(error),
                ),
            )
            self.evidence.append(result.evidence_summary())
            return result

        invocation_policy = self.policy_engine.evaluate(
            PolicyActionRequest(
                source=PolicySource.REPLAY,
                action="navigate",
                url=str(invocation.target_url),
                declared_risk=RiskClass.READ_ONLY,
                step_id="invocation-target",
                capability_id=capability.id,
            )
        )
        self.evidence.append(invocation_policy)
        if invocation_policy.decision != PolicyDecisionType.ALLOW:
            result = self._policy_interruption_result(
                capability,
                invocation,
                decision=invocation_policy,
                current_url=str(invocation.target_url),
            )
            self.evidence.append(result.evidence_summary())
            return result

        started = False
        result: ReplayResult | None = None
        try:
            async with asyncio.timeout(self.config.overall_timeout_seconds):
                await self.surface.start()
                started = True
                await self.surface.navigate(str(invocation.target_url))
                result = await self._execute(capability, invocation)
                if result.status != ReplayStatus.SUCCESS:
                    result = await self._attach_screenshot(result)
        except TimeoutError:
            result = self._result(
                capability,
                invocation,
                status=ReplayStatus.SURFACE_FAILURE,
                failure=ReplayFailure(
                    failure_type="ReplayTimeoutError",
                    message=(
                        "finite replay timeout reached "
                        f"({self.config.overall_timeout_seconds:g}s)"
                    ),
                    step_id=self._active_step_id,
                    action=self._active_action,
                    expected_target=self._active_target,
                    locator_attempts=_locator_attempts(self._active_target),
                    current_url=await self._safe_current_url(),
                ),
                steps_executed=self._completed_steps,
            )
        except SurfaceError as error:
            result = self._result(
                capability,
                invocation,
                status=ReplayStatus.SURFACE_FAILURE,
                steps_executed=self._completed_steps,
                failure=self._surface_failure(error),
            )
            if started:
                result = await self._attach_screenshot(result)
        finally:
            if started:
                try:
                    await self.surface.stop()
                except SurfaceError as error:
                    result = self._result(
                        capability,
                        invocation,
                        status=ReplayStatus.SURFACE_FAILURE,
                        outputs=result.outputs if result is not None else None,
                        steps_executed=(
                            result.steps_executed if result is not None else 0
                        ),
                        screenshot_path=(
                            result.screenshot_path if result is not None else None
                        ),
                        failure=ReplayFailure(
                            failure_type=type(error).__name__,
                            message=(
                                "browser resource teardown failed: "
                                + safe_surface_error_message(error)
                            ),
                        ),
                    )

        assert result is not None
        self.evidence.append(result.evidence_summary())
        return result

    async def _execute(
        self,
        capability: CapabilityArtifact,
        invocation: ReplayInvocation,
    ) -> ReplayResult:
        for step_number, step in enumerate(capability.steps, start=1):
            self._active_step_id = step.id
            self._active_action = step.action
            self._active_target = getattr(step, "target", None)
            current_url = await self.surface.current_url()
            action_url = (
                resolve_action_url(step.url, current_url)
                if isinstance(step, NavigateStep)
                else current_url
            )
            policy_decision = self.policy_engine.evaluate(
                PolicyActionRequest(
                    source=PolicySource.REPLAY,
                    action=step.action,
                    url=action_url,
                    declared_risk=step.risk or capability.risk,
                    step_id=step.id,
                    capability_id=capability.id,
                    target=self._active_target,
                )
            )
            self.evidence.append(policy_decision)
            if policy_decision.decision != PolicyDecisionType.ALLOW:
                return self._policy_interruption_result(
                    capability,
                    invocation,
                    decision=policy_decision,
                    current_url=current_url,
                )
            started_at = monotonic()
            try:
                resolution, current_url = await self._execute_step(
                    step,
                    invocation,
                )
                evidence_status = EvidenceStatus.SUCCESS
            except SurfaceTimeoutError as error:
                progress_target = self._progress_target(capability, step_number)
                if progress_target is None:
                    failure = self._surface_failure(error)
                    self._record_failed_step(step_number, step, started_at, failure)
                    return self._result(
                        capability,
                        invocation,
                        status=ReplayStatus.FAILURE,
                        steps_executed=self._completed_steps,
                        failure=failure,
                    )
                recovery = await self.recovery_policy.recover_slow_load(
                    surface=self.surface,
                    step_id=step.id,
                    progress_target=progress_target,
                )
                for event in recovery.events:
                    self._recoveries.append(event)
                    self.evidence.append(event)
                if not recovery.recovered:
                    failure = self._surface_failure(error).model_copy(
                        update={
                            "expected": "the next capability target to become visible",
                            "observed": "bounded slow-load recovery was exhausted",
                            "recovery_attempts": len(recovery.events),
                        }
                    )
                    self._record_failed_step(step_number, step, started_at, failure)
                    return self._result(
                        capability,
                        invocation,
                        status=ReplayStatus.FAILURE,
                        steps_executed=self._completed_steps,
                        failure=failure,
                    )
                resolution = None
                current_url = await self.surface.current_url()
                evidence_status = EvidenceStatus.RECOVERED
            except ReplayValidationError as error:
                failure = ReplayFailure(
                    failure_type=type(error).__name__,
                    message=str(error),
                    step_id=step.id,
                    action=step.action,
                    expected_target=self._active_target,
                    locator_attempts=_locator_attempts(self._active_target),
                    current_url=await self._safe_current_url(),
                )
                self._record_failed_step(step_number, step, started_at, failure)
                return self._result(
                    capability,
                    invocation,
                    status=ReplayStatus.VALIDATION_FAILURE,
                    steps_executed=self._completed_steps,
                    failure=failure,
                )
            except SurfaceError as error:
                failure = self._surface_failure(error)
                self._record_failed_step(step_number, step, started_at, failure)
                return self._result(
                    capability,
                    invocation,
                    status=ReplayStatus.SURFACE_FAILURE,
                    steps_executed=self._completed_steps,
                    failure=failure,
                )

            self._completed_steps += 1
            self.evidence.append(
                ReplayStepEvidence(
                    step_number=step_number,
                    step_id=step.id,
                    action=step.action,
                    target=self._active_target,
                    resolved_locator=resolution,
                    status=evidence_status,
                    duration_ms=_duration_ms(started_at),
                    current_url=current_url,
                )
            )

            signal = self.detector.detect(await self.surface.observe())
            if signal is not None:
                self.evidence.append(
                    RuntimeStateEvidence(
                        step_id=step.id,
                        code=signal.code,
                        classification=signal.classification,
                        observed=signal.observed,
                        current_url=signal.current_url,
                    )
                )
                return self._runtime_result(
                    capability,
                    invocation,
                    signal=signal,
                    step_id=step.id,
                )

        self._active_step_id = None
        self._active_action = "extract"
        outputs: dict[str, str] = {}
        for extraction in capability.output_extractions:
            self._active_target = extraction.target
            policy_decision = self.policy_engine.evaluate(
                PolicyActionRequest(
                    source=PolicySource.REPLAY,
                    action="read",
                    url=await self.surface.current_url(),
                    declared_risk=RiskClass.READ_ONLY,
                    step_id=f"extract-{extraction.output}",
                    capability_id=capability.id,
                    target=extraction.target,
                )
            )
            self.evidence.append(policy_decision)
            if policy_decision.decision != PolicyDecisionType.ALLOW:
                return self._policy_interruption_result(
                    capability,
                    invocation,
                    decision=policy_decision,
                    current_url=await self.surface.current_url(),
                )
            started_at = monotonic()
            try:
                extracted = await extract_output(self.surface, extraction)
            except (ReplayExtractionError, SurfaceError) as error:
                if isinstance(error, SurfaceError):
                    failure = self._surface_failure(error)
                else:
                    failure = ReplayFailure(
                        failure_type=type(error).__name__,
                        message=str(error),
                        action="extract",
                        expected_target=extraction.target,
                        locator_attempts=_locator_attempts(extraction.target),
                        current_url=await self._safe_current_url(),
                    )
                self.evidence.append(
                    ReplayExtractionEvidence(
                        output=extraction.output,
                        operation=extraction.operation,
                        target=extraction.target,
                        status=EvidenceStatus.FAILURE,
                        duration_ms=_duration_ms(started_at),
                        current_url=failure.current_url,
                        failure=failure,
                    )
                )
                return self._result(
                    capability,
                    invocation,
                    status=ReplayStatus.EXTRACTION_FAILURE,
                    outputs=outputs,
                    steps_executed=self._completed_steps,
                    failure=failure,
                )

            outputs[extracted.output] = extracted.value
            self.evidence.append(
                ReplayExtractionEvidence(
                    output=extraction.output,
                    operation=extraction.operation,
                    target=extraction.target,
                    resolved_locator=extracted.resolution,
                    status=EvidenceStatus.SUCCESS,
                    duration_ms=_duration_ms(started_at),
                    current_url=extracted.current_url,
                    value=extracted.value,
                )
            )

        checkpoint = capability.success_checkpoint
        self._active_action = "checkpoint"
        matching_extraction = next(
            item
            for item in capability.output_extractions
            if item.output == checkpoint.output
        )
        self._active_target = matching_extraction.target
        policy_decision = self.policy_engine.evaluate(
            PolicyActionRequest(
                source=PolicySource.REPLAY,
                action="wait",
                url=await self.surface.current_url(),
                declared_risk=RiskClass.READ_ONLY,
                step_id=f"checkpoint-{checkpoint.output}",
                capability_id=capability.id,
                target=self._active_target,
            )
        )
        self.evidence.append(policy_decision)
        if policy_decision.decision != PolicyDecisionType.ALLOW:
            return self._policy_interruption_result(
                capability,
                invocation,
                decision=policy_decision,
                current_url=await self.surface.current_url(),
            )
        started_at = monotonic()
        try:
            resolution = await verify_output_available(
                self.surface,
                checkpoint,
                outputs,
                capability.output_extractions,
            )
        except (ReplayCheckpointError, SurfaceError) as error:
            if isinstance(error, SurfaceError):
                failure = self._surface_failure(error)
            else:
                failure = ReplayFailure(
                    failure_type=type(error).__name__,
                    message=str(error),
                    action="checkpoint",
                    expected_target=self._active_target,
                    locator_attempts=_locator_attempts(self._active_target),
                    current_url=await self._safe_current_url(),
                )
            self.evidence.append(
                ReplayCheckpointEvidence(
                    checkpoint_type=checkpoint.type,
                    output=checkpoint.output,
                    require_target_visible=checkpoint.require_target_visible,
                    status=EvidenceStatus.FAILURE,
                    duration_ms=_duration_ms(started_at),
                    current_url=failure.current_url,
                    failure=failure,
                )
            )
            return self._result(
                capability,
                invocation,
                status=ReplayStatus.CHECKPOINT_FAILURE,
                outputs=outputs,
                steps_executed=self._completed_steps,
                failure=failure,
            )

        current_url = await self.surface.current_url()
        self.evidence.append(
            ReplayCheckpointEvidence(
                checkpoint_type=checkpoint.type,
                output=checkpoint.output,
                require_target_visible=checkpoint.require_target_visible,
                resolved_locator=resolution,
                status=EvidenceStatus.SUCCESS,
                duration_ms=_duration_ms(started_at),
                current_url=current_url,
            )
        )
        screenshot = await self.surface.screenshot(
            self.config.final_screenshot_path
        )
        return self._result(
            capability,
            invocation,
            status=ReplayStatus.SUCCESS,
            outputs=outputs,
            steps_executed=self._completed_steps,
            screenshot_path=screenshot.path,
        )

    async def _execute_step(
        self,
        step: NavigateStep | ClickStep | FillStep | ReadStep | WaitStep,
        invocation: ReplayInvocation,
    ) -> tuple[LocatorResolutionEvidence | None, str]:
        if isinstance(step, NavigateStep):
            result = await self.surface.navigate(step.url)
            return None, result.url
        if isinstance(step, ClickStep):
            result = await self.surface.click(step.target)
            return result.resolution, result.url
        if isinstance(step, FillStep):
            result = await self.surface.fill(
                step.target,
                resolve_step_value(step.value, invocation.parameters),
            )
            return result.resolution, result.url
        if isinstance(step, ReadStep):
            result = await self.surface.read(step.target)
            return result.resolution, result.url
        if isinstance(step, WaitStep):
            result = await self.surface.wait_for(step.target)
            return result.resolution, result.url
        raise ReplayValidationError(f"unsupported replay action: {step.action}")

    def _record_failed_step(
        self,
        step_number: int,
        step: NavigateStep | ClickStep | FillStep | ReadStep | WaitStep,
        started_at: float,
        failure: ReplayFailure,
    ) -> None:
        self.evidence.append(
            ReplayStepEvidence(
                step_number=step_number,
                step_id=step.id,
                action=step.action,
                target=self._active_target,
                status=EvidenceStatus.FAILURE,
                duration_ms=_duration_ms(started_at),
                current_url=failure.current_url,
                failure=failure,
            )
        )

    def _surface_failure(self, error: SurfaceError) -> ReplayFailure:
        return ReplayFailure(
            failure_type=type(error).__name__,
            message=safe_surface_error_message(error),
            step_id=self._active_step_id,
            action=self._active_action or error.context.action,
            expected=(
                "resolve and execute the capability target"
                if self._active_target is not None
                else "complete the surface operation"
            ),
            observed=type(error).__name__,
            expected_target=self._active_target,
            locator_attempts=_locator_attempts(self._active_target),
            current_url=error.context.current_url,
        )

    def _progress_target(
        self,
        capability: CapabilityArtifact,
        step_number: int,
    ) -> LocatorBundle | None:
        if step_number < len(capability.steps):
            return getattr(capability.steps[step_number], "target", None)
        if capability.output_extractions:
            return capability.output_extractions[0].target
        return None

    def _runtime_result(
        self,
        capability: CapabilityArtifact,
        invocation: ReplayInvocation,
        *,
        signal: RuntimeSignal,
        step_id: str,
    ) -> ReplayResult:
        if signal.classification == RuntimeClassification.BUSINESS_OUTCOME:
            return self._result(
                capability,
                invocation,
                status=ReplayStatus.BUSINESS_OUTCOME,
                steps_executed=self._completed_steps,
                outcome=BusinessOutcome(
                    code=BusinessOutcomeCode(signal.code.value),
                    message=signal.message,
                ),
            )

        reason = (
            EscalationReason.UNEXPECTED_DIALOG
            if signal.code == RuntimeStateCode.UNEXPECTED_DIALOG
            else EscalationReason.SESSION_EXPIRED
        )
        return self._result(
            capability,
            invocation,
            status=ReplayStatus.ESCALATION_REQUIRED,
            steps_executed=self._completed_steps,
            escalation=EscalationCondition(
                reason=reason,
                message=signal.message,
                step_id=step_id,
                observed=signal.observed,
                current_url=signal.current_url,
            ),
        )

    def _policy_interruption_result(
        self,
        capability: CapabilityArtifact,
        invocation: ReplayInvocation,
        *,
        decision: PolicyDecision,
        current_url: str,
    ) -> ReplayResult:
        if decision.decision == PolicyDecisionType.BLOCK:
            return self._result(
                capability,
                invocation,
                status=ReplayStatus.FAILURE,
                steps_executed=self._completed_steps,
                policy_decision=decision,
                failure=ReplayFailure(
                    failure_type="PolicyBlockedError",
                    message=decision.reason,
                    step_id=decision.step_id,
                    action=decision.action,
                    expected="an action allowed by explicit policy",
                    observed=decision.rule_id,
                    current_url=current_url,
                    evidence_references=(str(self.evidence.path),),
                ),
            )

        return self._result(
            capability,
            invocation,
            status=ReplayStatus.ESCALATION_REQUIRED,
            steps_executed=self._completed_steps,
            policy_decision=decision,
            escalation=EscalationCondition(
                reason=EscalationReason.POLICY_CONFIRMATION_REQUIRED,
                message=decision.reason,
                step_id=decision.step_id,
                observed=f"policy_rule:{decision.rule_id}",
                current_url=current_url,
            ),
        )
    async def _attach_screenshot(self, result: ReplayResult) -> ReplayResult:
        try:
            screenshot = await self.surface.screenshot(
                self.config.final_screenshot_path
            )
        except SurfaceError:
            return result

        failure = result.failure
        if failure is not None:
            failure = failure.model_copy(
                update={
                    "evidence_references": (
                        str(self.evidence.path),
                        screenshot.path,
                    )
                }
            )
        return result.model_copy(
            update={
                "screenshot_path": screenshot.path,
                "failure": failure,
            }
        )

    async def _safe_current_url(self) -> str | None:
        try:
            return await self.surface.current_url()
        except SurfaceError:
            return None

    def _result(
        self,
        capability: CapabilityArtifact,
        invocation: ReplayInvocation,
        *,
        status: ReplayStatus,
        outputs: dict[str, str] | None = None,
        steps_executed: int = 0,
        screenshot_path: str | None = None,
        failure: ReplayFailure | None = None,
        outcome: BusinessOutcome | None = None,
        escalation: EscalationCondition | None = None,
        policy_decision: PolicyDecision | None = None,
    ) -> ReplayResult:
        return ReplayResult(
            status=status,
            capability_id=capability.id,
            capability_version=capability.version,
            parameters=invocation.parameters,
            outputs=outputs or {},
            steps_executed=steps_executed,
            outcome=outcome,
            escalation=escalation,
            recoveries=tuple(self._recoveries),
            policy_decision=policy_decision,
            evidence_path=str(self.evidence.path),
            screenshot_path=screenshot_path,
            failure=failure,
        )
