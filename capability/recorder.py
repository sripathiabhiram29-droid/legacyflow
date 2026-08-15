"""Deterministically normalize successful discovery into a capability artifact."""

import re
from collections.abc import Sequence

from capability.models import (
    ApplicationMetadata,
    CapabilityMetadata,
    CapabilityStep,
    ClickStep,
    FillStep,
    NavigateStep,
    OutputDefinition,
    OutputExtraction,
    RiskClass,
    ReadStep,
    SuccessCheckpoint,
    WaitStep,
)
from capability.parameterization import (
    DiscoveredInput,
    input_definitions,
    parameterize_action_value,
)
from capability.schema import CapabilityArtifact
from discovery.models import (
    ClickDecision,
    DiscoveryResult,
    DiscoveryStatus,
    DiscoveryTranscriptStep,
    ExecutionStatus,
    FillDecision,
    FinishDecision,
    NavigateDecision,
    ReadDecision,
    WaitDecision,
)
from surface.models import (
    LocatorBundle,
    LocatorResolutionEvidence,
    LocatorStrategy,
    ObservedControl,
    TargetLocator,
)


class CapabilityRecordingError(ValueError):
    pass


def discovery_result_from_transcript(
    transcript: Sequence[DiscoveryTranscriptStep],
    *,
    transcript_path: str,
    goal: str,
    discovery_model: str,
    screenshot_path: str | None = None,
) -> DiscoveryResult:
    if not transcript:
        raise CapabilityRecordingError("discovery transcript is empty")
    final = transcript[-1]
    if not isinstance(final.decision, FinishDecision):
        raise CapabilityRecordingError("discovery transcript does not end in finish")
    if final.execution.status != ExecutionStatus.SUCCESS:
        raise CapabilityRecordingError("discovery finish step was not successful")
    return DiscoveryResult(
        status=DiscoveryStatus.SUCCESS,
        goal=goal,
        steps_executed=len(transcript),
        outputs=final.decision.output_mapping(),
        transcript_path=transcript_path,
        final_url=final.execution.resulting_url,
        reason=final.decision.reason,
        model=discovery_model,
        screenshot_path=screenshot_path,
    )


class CapabilityRecorder:
    @classmethod
    def record(
        cls,
        *,
        discovery_result: DiscoveryResult,
        transcript: Sequence[DiscoveryTranscriptStep],
        metadata: CapabilityMetadata,
        application: ApplicationMetadata,
        inputs: tuple[DiscoveredInput, ...],
        outputs: dict[str, OutputDefinition],
        output_extractions: tuple[OutputExtraction, ...],
        success_checkpoint: SuccessCheckpoint,
        risk: RiskClass,
    ) -> CapabilityArtifact:
        if discovery_result.status != DiscoveryStatus.SUCCESS:
            raise CapabilityRecordingError(
                f"only successful discovery can be recorded; got "
                f"{discovery_result.status.value}"
            )
        if not transcript:
            raise CapabilityRecordingError("discovery transcript is empty")
        final = transcript[-1]
        if not isinstance(final.decision, FinishDecision):
            raise CapabilityRecordingError("successful discovery must end in finish")
        if final.execution.status != ExecutionStatus.SUCCESS:
            raise CapabilityRecordingError("finish step must be successful")
        missing_evidence = outputs.keys() - discovery_result.outputs.keys()
        if missing_evidence:
            raise CapabilityRecordingError(
                "declared outputs were not observed during discovery: "
                + ", ".join(sorted(missing_evidence))
            )

        normalized_steps = cls._normalize_steps(transcript, inputs)
        if not normalized_steps:
            raise CapabilityRecordingError("discovery produced no successful actions")
        created_at = final.timestamp
        discovery_target = transcript[0].observation_summary.url
        model = discovery_result.model
        if model is None:
            raise CapabilityRecordingError("discovery model is required for provenance")

        from capability.models import CapabilityProvenance

        return CapabilityArtifact(
            id=metadata.id,
            name=metadata.name,
            description=metadata.description,
            version=metadata.version,
            schema_version=metadata.schema_version,
            status=metadata.status,
            application=application,
            risk=risk,
            inputs=input_definitions(inputs),
            outputs=outputs,
            steps=normalized_steps,
            output_extractions=output_extractions,
            success_checkpoint=success_checkpoint,
            provenance=CapabilityProvenance(
                created_at=created_at,
                discovery_model=model,
                discovery_target=discovery_target,
                source_transcript_path=discovery_result.transcript_path,
                source_screenshot_path=discovery_result.screenshot_path,
            ),
        )

    @classmethod
    def _normalize_steps(
        cls,
        transcript: Sequence[DiscoveryTranscriptStep],
        inputs: tuple[DiscoveredInput, ...],
    ) -> tuple[CapabilityStep, ...]:
        steps: list[CapabilityStep] = []
        used_ids: set[str] = set()
        for evidence in transcript:
            decision = evidence.decision
            if decision is None or isinstance(decision, FinishDecision):
                continue
            if evidence.execution.status != ExecutionStatus.SUCCESS:
                continue

            if isinstance(decision, NavigateDecision):
                step_id = cls._unique_step_id(
                    f"navigate-{cls._slug(decision.url)}", used_ids
                )
                steps.append(
                    NavigateStep(
                        id=step_id,
                        action="navigate",
                        url=decision.url,
                        description="Navigate to the discovered application location.",
                    )
                )
                continue

            if not isinstance(
                decision,
                (ClickDecision, FillDecision, ReadDecision, WaitDecision),
            ):
                raise CapabilityRecordingError(
                    f"unsupported discovery action: {decision.action}"
                )
            selected = evidence.execution.locator_used
            if selected is None:
                raise CapabilityRecordingError(
                    f"successful {decision.action} step has no locator evidence"
                )
            target = cls._locator_bundle(evidence, decision.target, selected)
            step_id = cls._unique_step_id(
                f"{decision.action}-{cls._slug(selected.selected_value)}",
                used_ids,
            )
            description = (
                f"{decision.action.capitalize()} the "
                f"{selected.selected_value} control."
            )
            common = {
                "id": step_id,
                "target": target,
                "selected_during_discovery": selected,
                "description": description,
            }
            if isinstance(decision, ClickDecision):
                steps.append(ClickStep(action="click", **common))
            elif isinstance(decision, FillDecision):
                steps.append(
                    FillStep(
                        action="fill",
                        value=parameterize_action_value(decision.value, inputs),
                        **common,
                    )
                )
            elif isinstance(decision, ReadDecision):
                steps.append(ReadStep(action="read", **common))
            else:
                steps.append(WaitStep(action="wait", **common))
        return tuple(steps)

    @staticmethod
    def _locator_bundle(
        evidence: DiscoveryTranscriptStep,
        discovered: TargetLocator,
        selected: LocatorResolutionEvidence,
    ) -> LocatorBundle:
        primary = TargetLocator(
            strategy=selected.selected_strategy,
            value=selected.selected_value,
            role=selected.selected_role,
            exact=discovered.exact,
        )
        candidates: list[TargetLocator] = []
        if discovered != primary:
            candidates.append(discovered)
        control = CapabilityRecorder._matching_control(
            evidence.observation_summary.controls,
            selected,
        )
        if control is not None:
            if control.label:
                candidates.append(
                    TargetLocator(
                        strategy=LocatorStrategy.LABEL,
                        value=control.label,
                        exact=True,
                    )
                )
            if control.text:
                candidates.append(
                    TargetLocator(
                        strategy=LocatorStrategy.TEXT,
                        value=control.text,
                        exact=True,
                    )
                )

        ordered: list[TargetLocator] = []
        for candidate in candidates:
            if candidate != primary and candidate not in ordered:
                ordered.append(candidate)
        return LocatorBundle(primary=primary, fallbacks=tuple(ordered))

    @staticmethod
    def _matching_control(
        controls: tuple[ObservedControl, ...],
        selected: LocatorResolutionEvidence,
    ) -> ObservedControl | None:
        for control in controls:
            values = {control.name, control.label, control.text}
            if selected.selected_value in values and (
                selected.selected_role is None
                or control.role == selected.selected_role
            ):
                return control
        return None

    @staticmethod
    def _slug(value: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
        return slug[:100] or "step"

    @staticmethod
    def _unique_step_id(base: str, used_ids: set[str]) -> str:
        candidate = base
        suffix = 2
        while candidate in used_ids:
            candidate = f"{base}-{suffix}"
            suffix += 1
        used_ids.add(candidate)
        return candidate
