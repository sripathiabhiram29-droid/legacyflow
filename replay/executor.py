"""Execute a capability artifact exactly, with no model decision path."""

import asyncio
from time import monotonic
from uuid import uuid4

from capability.models import (
    ClickStep,
    FillStep,
    NavigateStep,
    ReadStep,
    WaitStep,
    RiskClass,
)
from capability.schema import CapabilityArtifact
from escalation.controller import HandoffController
from escalation.errors import AutomationControlError
from escalation.models import (
    HandoffOutcome,
    HandoffOutcomeCode,
    HandoffValidation,
    InterventionRequest,
    InterventionRisk,
)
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
from tenant.errors import TenantVariantMismatch
from tenant.models import (
    TenantBinding,
    TenantBindingResolved,
    TenantResolution,
    TenantVariantMismatchEvidence,
)
from tenant.resolution import resolve_tenant_capability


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
        handoff_controller: HandoffController | None = None,
    ) -> None:
        if (
            handoff_controller is not None
            and handoff_controller.live_surface is not surface
        ):
            raise ValueError(
                "handoff controller must retain the ReplayExecutor surface"
            )
        self.handoff_controller = handoff_controller
        self.surface = (
            handoff_controller.automation_surface
            if handoff_controller is not None
            else surface
        )
        self.config = config
        self.evidence = ReplayEvidenceWriter(config.evidence_path)
        self.detector = detector or RuntimeStateDetector()
        self.recovery_policy = recovery_policy or DeterministicRecoveryPolicy(
            max_attempts=config.recovery_attempt_limit
        )
        self.policy_engine = policy_engine or PolicyEngine()
        if self.handoff_controller is not None:
            self.handoff_controller.bind_evidence(self.evidence)
        self._run_id = f"run-{uuid4()}"
        self._active_step_id: str | None = None
        self._active_action: str | None = None
        self._active_target: LocatorBundle | None = None
        self._completed_steps = 0
        self._recoveries = []
        self._handoffs: list[HandoffOutcome] = []
        self._base_capability: CapabilityArtifact | None = None
        self._tenant_binding: TenantBinding | None = None
        self._tenant_resolution: TenantResolution | None = None

    async def run(
        self,
        capability: CapabilityArtifact,
        invocation: ReplayInvocation,
        tenant_binding: TenantBinding | None = None,
    ) -> ReplayResult:
        """Validate first, then execute with finite timeout and guaranteed cleanup."""

        self._run_id = f"run-{uuid4()}"
        self.evidence.reset(self._run_id)
        self._active_step_id = None
        self._active_action = None
        self._active_target = None
        self._completed_steps = 0
        self._recoveries = []
        self._handoffs = []
        self._base_capability = capability
        self._tenant_binding = tenant_binding
        self._tenant_resolution = None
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

        if tenant_binding is not None:
            try:
                resolution = resolve_tenant_capability(
                    capability,
                    tenant_binding,
                    target_url=str(invocation.target_url),
                )
            except TenantVariantMismatch as error:
                self.evidence.append(
                    TenantVariantMismatchEvidence(
                        tenant=error.tenant,
                        capability_id=error.capability_id,
                        binding_version=error.binding_version,
                        component=error.component,
                        expected=error.expected,
                        observed=error.observed,
                    )
                )
                result = self._result(
                    capability,
                    invocation,
                    status=ReplayStatus.FAILURE,
                    failure=ReplayFailure(
                        failure_type="TenantVariantMismatch",
                        message=str(error),
                        action="tenant_resolution",
                        expected=error.expected,
                        observed=error.observed,
                        current_url=str(invocation.target_url),
                        evidence_references=(str(self.evidence.path),),
                    ),
                )
                self.evidence.append(result.evidence_summary())
                return result
            self._tenant_resolution = resolution
            capability = resolution.resolved_capability
            self.evidence.append(
                TenantBindingResolved(
                    tenant=tenant_binding.tenant_id,
                    base_capability_id=self._base_capability.id,
                    base_capability_version=self._base_capability.version,
                    binding_version=tenant_binding.binding_version,
                    override_count=len(resolution.events),
                )
            )
            for event in resolution.events:
                self.evidence.append(event)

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
                if (
                    policy_decision.decision
                    == PolicyDecisionType.REQUIRE_CONFIRMATION
                    and self.handoff_controller is not None
                ):
                    outcome = await self._request_handoff(
                        capability,
                        reason=EscalationReason.POLICY_CONFIRMATION_REQUIRED,
                        reason_message=policy_decision.reason,
                        current_url=current_url,
                        current_step_id=step.id,
                        risk=InterventionRisk(policy_decision.risk.value),
                        runtime_state=f"policy_rule:{policy_decision.rule_id}",
                    )
                    if outcome.code == HandoffOutcomeCode.RESUMED_AFTER_HUMAN:
                        # The human performed the approved mock action. The
                        # dangerous capability step is deliberately skipped.
                        continue
                    return self._handoff_interruption_result(
                        capability,
                        invocation,
                        outcome=outcome,
                        escalation=EscalationCondition(
                            reason=EscalationReason.POLICY_CONFIRMATION_REQUIRED,
                            message=policy_decision.reason,
                            step_id=step.id,
                            observed=f"policy_rule:{policy_decision.rule_id}",
                            current_url=current_url,
                        ),
                        policy_decision=policy_decision,
                    )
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
                runtime_result = await self._runtime_result(
                    capability,
                    invocation,
                    signal=signal,
                    step_id=step.id,
                )
                if runtime_result is not None:
                    return runtime_result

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

    async def _runtime_result(
        self,
        capability: CapabilityArtifact,
        invocation: ReplayInvocation,
        *,
        signal: RuntimeSignal,
        step_id: str,
    ) -> ReplayResult | None:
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
        escalation = EscalationCondition(
            reason=reason,
            message=signal.message,
            step_id=step_id,
            observed=signal.observed,
            current_url=signal.current_url,
        )
        if self.handoff_controller is not None:
            outcome = await self._request_handoff(
                capability,
                reason=reason,
                reason_message=signal.message,
                current_url=signal.current_url,
                current_step_id=step_id,
                risk=InterventionRisk.READ_ONLY,
                runtime_state=signal.code.value,
            )
            if outcome.code == HandoffOutcomeCode.RESUMED_AFTER_HUMAN:
                return None
            return self._handoff_interruption_result(
                capability,
                invocation,
                outcome=outcome,
                escalation=escalation,
            )
        return self._result(
            capability,
            invocation,
            status=ReplayStatus.ESCALATION_REQUIRED,
            steps_executed=self._completed_steps,
            escalation=escalation,
        )

    async def _request_handoff(
        self,
        capability: CapabilityArtifact,
        *,
        reason: EscalationReason,
        reason_message: str,
        current_url: str,
        current_step_id: str | None,
        risk: InterventionRisk,
        runtime_state: str | None,
    ) -> HandoffOutcome:
        assert self.handoff_controller is not None
        before_path, after_path = self._handoff_screenshot_paths()
        request = InterventionRequest(
            intervention_id=f"intervention-{uuid4()}",
            run_id=self._run_id,
            capability_id=capability.id,
            capability_version=capability.version,
            current_step_id=current_step_id,
            current_url=current_url,
            reason_code=reason.value,
            reason=reason_message,
            risk=risk,
            screenshot_path=str(before_path),
            runtime_state=runtime_state,
        )
        outcome = await self.handoff_controller.handoff(
            request,
            before_screenshot_path=before_path,
            after_screenshot_path=after_path,
            validate=lambda observation: self._validate_post_handoff(
                reason,
                observation,
            ),
        )
        self._handoffs.append(outcome)
        return outcome

    def _handoff_screenshot_paths(self):
        final_path = self.config.final_screenshot_path
        before = self.config.handoff_before_screenshot_path or final_path.with_name(
            f"{final_path.stem}-before-handoff{final_path.suffix}"
        )
        after = self.config.handoff_after_screenshot_path or final_path.with_name(
            f"{final_path.stem}-after-handoff{final_path.suffix}"
        )
        return before, after

    def _validate_post_handoff(
        self,
        reason: EscalationReason,
        observation,
    ) -> HandoffValidation:
        signal = self.detector.detect(observation)
        runtime_state = signal.code.value if signal is not None else None
        if reason == EscalationReason.POLICY_CONFIRMATION_REQUIRED:
            completed = any(
                state.code == "HUMAN-ACTION-COMPLETED"
                for state in observation.application_states
            ) or "human_action=completed" in observation.url
            return HandoffValidation(
                resolved=completed,
                message=(
                    "Human action was observed; automation may resume with policy active."
                    if completed
                    else "The expected post-human completion state was not observed."
                ),
                runtime_state=(
                    "HUMAN-ACTION-COMPLETED" if completed else runtime_state
                ),
            )
        if reason == EscalationReason.UNEXPECTED_DIALOG:
            resolved = signal is None or signal.code != RuntimeStateCode.UNEXPECTED_DIALOG
            return HandoffValidation(
                resolved=resolved,
                message=(
                    "The dialog is no longer present; automation may resume."
                    if resolved
                    else "The unexpected dialog remains visible."
                ),
                runtime_state=runtime_state,
            )

        session_safe = (
            signal is None
            and "/accounts" in observation.url
            and "/savings" not in observation.url
        )
        return HandoffValidation(
            resolved=session_safe,
            message=(
                "The live session is back at the expected accounts state."
                if session_safe
                else (
                    "The session-expired state was re-observed, or the human returned "
                    "to a point where this run cannot safely continue."
                )
            ),
            runtime_state=runtime_state,
        )

    def _handoff_interruption_result(
        self,
        capability: CapabilityArtifact,
        invocation: ReplayInvocation,
        *,
        outcome: HandoffOutcome,
        escalation: EscalationCondition,
        policy_decision: PolicyDecision | None = None,
    ) -> ReplayResult:
        if outcome.code == HandoffOutcomeCode.HUMAN_ABORTED:
            return self._result(
                capability,
                invocation,
                status=ReplayStatus.FAILURE,
                steps_executed=self._completed_steps,
                screenshot_path=outcome.screenshot_after,
                policy_decision=policy_decision,
                failure=ReplayFailure(
                    failure_type="HumanAbortedError",
                    message=outcome.message,
                    step_id=escalation.step_id,
                    action=self._active_action,
                    current_url=outcome.url_after or outcome.url_before,
                ),
            )
        if outcome.code == HandoffOutcomeCode.HANDOFF_FAILURE:
            return self._result(
                capability,
                invocation,
                status=ReplayStatus.FAILURE,
                steps_executed=self._completed_steps,
                screenshot_path=outcome.screenshot_after,
                policy_decision=policy_decision,
                failure=ReplayFailure(
                    failure_type="HandoffFailureError",
                    message=outcome.message,
                    step_id=escalation.step_id,
                    action=self._active_action,
                    current_url=outcome.url_after or outcome.url_before,
                ),
            )
        return self._result(
            capability,
            invocation,
            status=ReplayStatus.ESCALATION_REQUIRED,
            steps_executed=self._completed_steps,
            screenshot_path=outcome.screenshot_after,
            policy_decision=policy_decision,
            escalation=escalation.model_copy(update={"message": outcome.message}),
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
        except (SurfaceError, AutomationControlError):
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
        except (SurfaceError, AutomationControlError):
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
            run_id=self._run_id,
            capability_id=capability.id,
            capability_version=capability.version,
            tenant=(
                self._tenant_binding.tenant_id
                if self._tenant_binding is not None
                else capability.application.tenant
            ),
            base_capability_id=(
                self._base_capability.id
                if self._base_capability is not None
                else capability.id
            ),
            base_capability_version=(
                self._base_capability.version
                if self._base_capability is not None
                else capability.version
            ),
            binding_version=(
                self._tenant_binding.binding_version
                if self._tenant_binding is not None
                else None
            ),
            parameters=invocation.parameters,
            outputs=outputs or {},
            steps_executed=steps_executed,
            outcome=outcome,
            escalation=escalation,
            recoveries=tuple(self._recoveries),
            policy_decision=policy_decision,
            handoffs=tuple(self._handoffs),
            evidence_path=str(self.evidence.path),
            screenshot_path=screenshot_path,
            failure=failure,
        )
