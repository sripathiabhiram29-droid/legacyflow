"""Typed application-visible states and deterministic recovery records."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from surface.models import LocatorResolutionEvidence


class RuntimeClassification(StrEnum):
    BUSINESS_OUTCOME = "business_outcome"
    RECOVERABLE_CONDITION = "recoverable_condition"
    ESCALATION_REQUIRED = "escalation_required"


class RuntimeStateCode(StrEnum):
    MEMBER_NOT_FOUND = "MEMBER_NOT_FOUND"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    UNEXPECTED_DIALOG = "UNEXPECTED_DIALOG"
    SESSION_EXPIRED = "SESSION_EXPIRED"


class EscalationReason(StrEnum):
    UNEXPECTED_DIALOG = "unexpected_dialog"
    SESSION_EXPIRED = "session_expired"
    POLICY_CONFIRMATION_REQUIRED = "policy_confirmation_required"


class RecoveryCondition(StrEnum):
    SLOW_LOAD = "slow_load"


class RecoveryResult(StrEnum):
    RECOVERED = "recovered"
    EXHAUSTED = "exhausted"


class RuntimeSignal(BaseModel):
    """One recognized state derived from bounded structured observation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: RuntimeStateCode
    classification: RuntimeClassification
    message: str = Field(min_length=1, max_length=500)
    observed: str = Field(min_length=1, max_length=300)
    current_url: str


class EscalationCondition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    reason: EscalationReason
    message: str = Field(min_length=1, max_length=500)
    step_id: str | None = None
    observed: str = Field(min_length=1, max_length=300)
    current_url: str


class RecoveryEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["recovery"] = "recovery"
    condition: RecoveryCondition
    step_id: str
    attempt: int = Field(ge=1, le=10)
    result: RecoveryResult
    duration_ms: int = Field(ge=0)
    current_url: str | None = None
    resolved_locator: LocatorResolutionEvidence | None = None


class RuntimeStateEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["runtime_state"] = "runtime_state"
    step_id: str | None = None
    code: RuntimeStateCode
    classification: RuntimeClassification
    observed: str
    current_url: str
