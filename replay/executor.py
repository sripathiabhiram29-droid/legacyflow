"""Execute a capability artifact exactly, with no model decision path."""

import asyncio
from time import monotonic

from capability.models import (
    ClickStep,
    FillStep,
    NavigateStep,
    ReadStep,
    WaitStep,
)
from capability.schema import CapabilityArtifact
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
from surface.base import Surface
from surface.errors import SurfaceError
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
    ) -> None:
        self.surface = surface
        self.config = config
        self.evidence = ReplayEvidenceWriter(config.evidence_path)
        self._active_step_id: str | None = None
        self._active_action: str | None = None
        self._active_target: LocatorBundle | None = None
        self._completed_steps = 0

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

        started = False
        result: ReplayResult | None = None
        try:
            async with asyncio.timeout(self.config.overall_timeout_seconds):
                await self.surface.start()
                started = True
                await self.surface.navigate(str(invocation.target_url))
                result = await self._execute(capability, invocation)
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
            started_at = monotonic()
            try:
                resolution, current_url = await self._execute_step(
                    step,
                    invocation,
                )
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
                    status=EvidenceStatus.SUCCESS,
                    duration_ms=_duration_ms(started_at),
                    current_url=current_url,
                )
            )

        self._active_step_id = None
        self._active_action = "extract"
        outputs: dict[str, str] = {}
        for extraction in capability.output_extractions:
            self._active_target = extraction.target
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
            expected_target=self._active_target,
            locator_attempts=_locator_attempts(self._active_target),
            current_url=error.context.current_url,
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
    ) -> ReplayResult:
        return ReplayResult(
            status=status,
            capability_id=capability.id,
            capability_version=capability.version,
            parameters=invocation.parameters,
            outputs=outputs or {},
            steps_executed=steps_executed,
            evidence_path=str(self.evidence.path),
            screenshot_path=screenshot_path,
            failure=failure,
        )
