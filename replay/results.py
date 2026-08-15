"""Structured replay outcomes and append-only JSONL evidence."""

from enum import StrEnum
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from escalation.models import HandoffOutcome
from policy.models import PolicyDecision
from policy.redaction import redact_sensitive
from replay.models import ReplayParameterValue
from runtime.models import EscalationCondition, RecoveryEvent
from runtime.outcomes import BusinessOutcome
from surface.models import LocatorBundle, LocatorResolutionEvidence, TargetLocator


class ReplayStatus(StrEnum):
    SUCCESS = "success"
    BUSINESS_OUTCOME = "business_outcome"
    FAILURE = "failure"
    ESCALATION_REQUIRED = "escalation_required"

    # Backward-compatible typed names now share the Stage 6 hard-failure category.
    VALIDATION_FAILURE = "failure"
    SURFACE_FAILURE = "failure"
    EXTRACTION_FAILURE = "failure"
    CHECKPOINT_FAILURE = "failure"


class EvidenceStatus(StrEnum):
    SUCCESS = "success"
    RECOVERED = "recovered"
    FAILURE = "failure"


class LocatorAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fallback_index: int = Field(ge=0)
    locator: TargetLocator


class HardReplayFailure(BaseModel):
    """Safe technical failure details suitable for CLI output and evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    failure_type: str
    message: str = Field(max_length=1_000)
    step_id: str | None = None
    action: str | None = None
    expected: str | None = Field(default=None, max_length=1_000)
    observed: str | None = Field(default=None, max_length=1_000)
    expected_target: LocatorBundle | None = None
    locator_attempts: tuple[LocatorAttempt, ...] = ()
    current_url: str | None = None
    recovery_attempts: int = Field(default=0, ge=0, le=10)
    evidence_references: tuple[str, ...] = ()


ReplayFailure = HardReplayFailure


class ReplayStepEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["step"] = "step"
    step_number: int = Field(ge=1)
    step_id: str
    action: str
    target: LocatorBundle | None = None
    resolved_locator: LocatorResolutionEvidence | None = None
    status: EvidenceStatus
    duration_ms: int = Field(ge=0)
    current_url: str | None = None
    failure: ReplayFailure | None = None


class ReplayExtractionEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["extraction"] = "extraction"
    output: str
    operation: str
    target: LocatorBundle
    resolved_locator: LocatorResolutionEvidence | None = None
    status: EvidenceStatus
    duration_ms: int = Field(ge=0)
    current_url: str | None = None
    value: str | None = None
    failure: ReplayFailure | None = None


class ReplayCheckpointEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["checkpoint"] = "checkpoint"
    checkpoint_type: str
    output: str
    require_target_visible: bool
    resolved_locator: LocatorResolutionEvidence | None = None
    status: EvidenceStatus
    duration_ms: int = Field(ge=0)
    current_url: str | None = None
    failure: ReplayFailure | None = None


class ReplaySummaryEvidence(BaseModel):
    """Terminal evidence omits invocation parameters and other form values."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["result"] = "result"
    run_id: str
    status: ReplayStatus
    capability_id: str
    capability_version: str
    tenant: str | None = None
    base_capability_id: str
    base_capability_version: str
    binding_version: str | None = None
    rediscovery: Literal[False] = False
    outputs: dict[str, str] = Field(default_factory=dict)
    steps_executed: int = Field(ge=0)
    llm_calls: Literal[0] = 0
    outcome: BusinessOutcome | None = None
    escalation: EscalationCondition | None = None
    recoveries: tuple[RecoveryEvent, ...] = ()
    policy_decision: PolicyDecision | None = None
    handoffs: tuple[HandoffOutcome, ...] = ()
    screenshot_path: str | None = None
    failure: ReplayFailure | None = None


class ReplayResult(BaseModel):
    """Complete typed result returned by the executor and printed by the CLI."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: ReplayStatus
    run_id: str
    capability_id: str
    capability_version: str
    tenant: str | None = None
    base_capability_id: str
    base_capability_version: str
    binding_version: str | None = None
    rediscovery: Literal[False] = False
    parameters: dict[str, ReplayParameterValue] = Field(default_factory=dict)
    outputs: dict[str, str] = Field(default_factory=dict)
    steps_executed: int = Field(ge=0)
    llm_calls: Literal[0] = 0
    outcome: BusinessOutcome | None = None
    escalation: EscalationCondition | None = None
    recoveries: tuple[RecoveryEvent, ...] = ()
    policy_decision: PolicyDecision | None = None
    handoffs: tuple[HandoffOutcome, ...] = ()
    evidence_path: str
    screenshot_path: str | None = None
    failure: ReplayFailure | None = None

    def evidence_summary(self) -> ReplaySummaryEvidence:
        return ReplaySummaryEvidence(
            status=self.status,
            run_id=self.run_id,
            capability_id=self.capability_id,
            capability_version=self.capability_version,
            tenant=self.tenant,
            base_capability_id=self.base_capability_id,
            base_capability_version=self.base_capability_version,
            binding_version=self.binding_version,
            rediscovery=self.rediscovery,
            outputs=self.outputs,
            steps_executed=self.steps_executed,
            outcome=self.outcome,
            escalation=self.escalation,
            recoveries=self.recoveries,
            policy_decision=self.policy_decision,
            handoffs=self.handoffs,
            screenshot_path=self.screenshot_path,
            failure=self.failure,
        )


class ReplayEvidenceWriter:
    """Write one validated evidence model per line without browser internals."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.run_id: str | None = None

    def reset(self, run_id: str | None = None) -> None:
        self.run_id = run_id
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("", encoding="utf-8")

    def append(self, record: BaseModel) -> None:
        with self.path.open("a", encoding="utf-8") as evidence:
            safe_record = redact_sensitive(record.model_dump(mode="json"))
            if self.run_id is not None:
                safe_record["run_id"] = self.run_id
            evidence.write(json.dumps(safe_record, separators=(",", ":")))
            evidence.write("\n")
