"""Typed state, request, and outcome models for human intervention."""

from datetime import datetime, timezone
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ControlState(StrEnum):
    AUTOMATION = "AUTOMATION"
    PAUSED_FOR_HUMAN = "PAUSED_FOR_HUMAN"
    HUMAN = "HUMAN"
    RETURNING_TO_AUTOMATION = "RETURNING_TO_AUTOMATION"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"


class InterventionRisk(StrEnum):
    READ_ONLY = "read_only"
    REVERSIBLE_WRITE = "reversible_write"
    IRREVERSIBLE = "irreversible"
    UNKNOWN = "unknown"


class OperatorDecision(StrEnum):
    RESUME = "resume"
    ABORT = "abort"


class HandoffOutcomeCode(StrEnum):
    RESUMED_AFTER_HUMAN = "resumed_after_human"
    HUMAN_COMPLETED = "human_completed"
    HUMAN_ABORTED = "human_aborted"
    ESCALATION_REMAINS_ACTIVE = "escalation_remains_active"
    HANDOFF_FAILURE = "handoff_failure"


class InterventionRequest(BaseModel):
    """Sanitized context given to a human operator."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["intervention_request"] = "intervention_request"
    intervention_id: str = Field(pattern=r"^intervention-[a-f0-9-]+$")
    run_id: str = Field(pattern=r"^run-[a-f0-9-]+$")
    capability_id: str = Field(min_length=1, max_length=200)
    capability_version: str = Field(min_length=1, max_length=100)
    goal: str | None = Field(default=None, max_length=1_000)
    current_step_id: str | None = Field(default=None, max_length=200)
    current_url: str = Field(min_length=1, max_length=2_000)
    reason_code: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=500)
    risk: InterventionRisk
    screenshot_path: str | None = Field(default=None, max_length=2_000)
    runtime_state: str | None = Field(default=None, max_length=200)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    current_control_owner: ControlState = ControlState.AUTOMATION


class OperatorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: OperatorDecision
    note: str | None = Field(default=None, max_length=500)


class HandoffValidation(BaseModel):
    """Bounded post-human validation, without raw page contents."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    resolved: bool
    message: str = Field(min_length=1, max_length=500)
    runtime_state: str | None = Field(default=None, max_length=200)


class OwnershipTransition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    from_state: ControlState
    to_state: ControlState
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class HandoffOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    intervention_id: str
    run_id: str
    code: HandoffOutcomeCode
    message: str = Field(min_length=1, max_length=500)
    operator_decision: OperatorDecision | None = None
    url_before: str
    url_after: str | None = None
    screenshot_before: str | None = None
    screenshot_after: str | None = None
    session_identity_before: str
    session_identity_after: str | None = None
    post_handoff_observed: bool = False
    runtime_state_after: str | None = None
