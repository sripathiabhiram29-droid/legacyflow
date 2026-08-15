"""Typed evidence events spanning automation and human control."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from escalation.models import ControlState, HandoffOutcomeCode, OperatorDecision


class _EventBase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    intervention_id: str
    run_id: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class HandoffRequestedEvent(_EventBase):
    event: Literal["handoff_requested"] = "handoff_requested"
    reason: str
    owner: ControlState
    current_step_id: str | None = None


class OwnershipStateChangedEvent(_EventBase):
    event: Literal["ownership_state_changed"] = "ownership_state_changed"
    from_state: ControlState
    to_state: ControlState


class ControlTransferredEvent(_EventBase):
    event: Literal["control_transferred"] = "control_transferred"
    from_owner: ControlState
    to_owner: ControlState
    session_identity: str


class HumanControlActiveEvent(_EventBase):
    event: Literal["human_control_active"] = "human_control_active"
    url_before: str
    screenshot_before: str | None = None


class HumanIntervalCompletedEvent(_EventBase):
    event: Literal["human_interval_completed"] = "human_interval_completed"
    decision: OperatorDecision
    url_after: str | None = None
    screenshot_after: str | None = None
    navigation_changed: bool | None = None


class PostHandoffObservationEvent(_EventBase):
    event: Literal["post_handoff_observation"] = "post_handoff_observation"
    current_url: str
    resolved: bool
    runtime_state: str | None = None


class AutomationResumedEvent(_EventBase):
    event: Literal["automation_resumed"] = "automation_resumed"
    current_url: str


class HumanAbortedEvent(_EventBase):
    event: Literal["human_aborted"] = "human_aborted"
    current_url: str | None = None


class HandoffFailureEvent(_EventBase):
    event: Literal["handoff_failure"] = "handoff_failure"
    message: str = Field(min_length=1, max_length=500)


class HandoffOutcomeEvent(_EventBase):
    event: Literal["handoff_outcome"] = "handoff_outcome"
    outcome: HandoffOutcomeCode
    message: str = Field(min_length=1, max_length=500)
