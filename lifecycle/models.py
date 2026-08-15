"""Typed external capability lifecycle and lightweight stability records."""

from datetime import datetime, timezone
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LifecycleStatus(StrEnum):
    DRAFT = "draft"
    VALIDATED = "validated"
    APPROVED = "approved"
    DEPRECATED = "deprecated"


class ValidationRunStatus(StrEnum):
    SUCCESS = "success"
    BUSINESS_OUTCOME = "business_outcome"
    HARD_FAILURE = "hard_failure"
    ESCALATION = "escalation"


class ValidationCase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    tenant: str = Field(pattern=r"^[a-z][a-z0-9_-]*$")
    member_id: str = Field(min_length=1, max_length=100)
    expected_output: dict[str, str] = Field(default_factory=dict)


class ValidationRun(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_number: int = Field(ge=1)
    case_id: str
    tenant: str
    status: ValidationRunStatus
    outputs: dict[str, str] = Field(default_factory=dict)
    expected_output_matched: bool
    recovery_events: int = Field(default=0, ge=0)
    llm_calls: Literal[0] = 0
    run_id: str | None = None
    failure_type: str | None = None


class StabilitySummary(BaseModel):
    """A bounded validation signal, not a statistical reliability claim."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    total_runs: int = Field(ge=0)
    successful_executions: int = Field(ge=0)
    business_outcomes: int = Field(ge=0)
    hard_failures: int = Field(ge=0)
    escalations: int = Field(ge=0)
    recovery_events: int = Field(ge=0)
    output_mismatches: int = Field(ge=0)
    success_rate: float = Field(ge=0, le=1)
    qualified_completion_rate: float = Field(ge=0, le=1)
    approved_for_unattended_replay: bool
    interpretation: Literal["lightweight_validation_signal"] = (
        "lightweight_validation_signal"
    )


class ValidationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_valid: bool
    artifact_integrity_valid: bool
    tenant_bindings_valid: bool
    replay_cases_total: int = Field(ge=0)
    replay_cases_passed: int = Field(ge=0)
    critical_policy_issues: int = Field(ge=0)
    llm_calls: Literal[0] = 0
    passed: bool
    failures: tuple[str, ...] = ()

    @model_validator(mode="after")
    def consistent_pass_flag(self) -> "ValidationSummary":
        derived = (
            self.schema_valid
            and self.artifact_integrity_valid
            and self.tenant_bindings_valid
            and self.replay_cases_total > 0
            and self.replay_cases_passed == self.replay_cases_total
            and self.critical_policy_issues == 0
            and not self.failures
        )
        if self.passed != derived:
            raise ValueError("validation passed flag is inconsistent with checks")
        return self


class LifecycleTransition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    from_status: LifecycleStatus
    to_status: LifecycleStatus
    reason: str = Field(min_length=1, max_length=500)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class CapabilityStatusRecord(BaseModel):
    """Lifecycle metadata stored separately from executable artifact bytes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    capability_id: str
    artifact_version: str
    artifact_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    name: str
    status: LifecycleStatus
    created_at: datetime
    validated_at: datetime | None = None
    approved_at: datetime | None = None
    validation_summary: ValidationSummary | None = None
    stability_summary: StabilitySummary | None = None
    tenants: tuple[str, ...] = ()
    transitions: tuple[LifecycleTransition, ...] = ()


class StabilityEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["capability_stability"] = "capability_stability"
    capability_id: str
    artifact_version: str
    runs: tuple[ValidationRun, ...]
    summary: StabilitySummary
    llm_calls: Literal[0] = 0


class CapabilityApprovalEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["capability_approval"] = "capability_approval"
    capability_id: str
    artifact_version: str
    initial_status: LifecycleStatus
    final_status: LifecycleStatus
    validation_summary: ValidationSummary
    stability_summary: StabilitySummary
    transitions: tuple[LifecycleTransition, ...]
    llm_calls: Literal[0] = 0
