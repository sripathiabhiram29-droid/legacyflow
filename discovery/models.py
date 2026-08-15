"""Strict, serializable contracts for discovery decisions and evidence."""

from datetime import datetime, timezone
from enum import StrEnum
from hashlib import sha256
from typing import Annotated, Any, Literal, TypeAlias

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    field_validator,
)

from policy.models import PolicyDecision
from surface.models import (
    LocatorResolutionEvidence,
    ObservedControl,
    ObservedDialog,
    SurfaceObservation,
    TargetLocator,
)


ParameterValue: TypeAlias = str | int | float | bool | None


class DiscoveryGoal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    goal: str = Field(min_length=1, max_length=1_000)
    target_url: AnyHttpUrl
    parameters: dict[str, ParameterValue] = Field(default_factory=dict)

    @field_validator("goal", mode="before")
    @classmethod
    def strip_goal(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class _DecisionBase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    reason: str = Field(min_length=1, max_length=300)

    @field_validator("reason", mode="before")
    @classmethod
    def strip_reason(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class NavigateDecision(_DecisionBase):
    action: Literal["navigate"]
    url: str = Field(min_length=1, max_length=2_000)


class ClickDecision(_DecisionBase):
    action: Literal["click"]
    target: TargetLocator


class FillDecision(_DecisionBase):
    action: Literal["fill"]
    target: TargetLocator
    value: str = Field(max_length=2_000)


class ReadDecision(_DecisionBase):
    action: Literal["read"]
    target: TargetLocator


class WaitDecision(_DecisionBase):
    action: Literal["wait"]
    target: TargetLocator


class DiscoveryOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(min_length=1, max_length=100)
    value: str = Field(max_length=4_000)


class FinishDecision(_DecisionBase):
    action: Literal["finish"]
    outputs: tuple[DiscoveryOutput, ...] = Field(min_length=1, max_length=20)

    @field_validator("outputs")
    @classmethod
    def unique_output_keys(
        cls,
        outputs: tuple[DiscoveryOutput, ...],
    ) -> tuple[DiscoveryOutput, ...]:
        keys = [output.key for output in outputs]
        if len(keys) != len(set(keys)):
            raise ValueError("finish output keys must be unique")
        return outputs

    def output_mapping(self) -> dict[str, str]:
        return {output.key: output.value for output in self.outputs}


class EscalateDecision(_DecisionBase):
    action: Literal["escalate"]


DiscoveryDecision = Annotated[
    NavigateDecision
    | ClickDecision
    | FillDecision
    | ReadDecision
    | WaitDecision
    | FinishDecision
    | EscalateDecision,
    Field(discriminator="action"),
]
DISCOVERY_DECISION_ADAPTER = TypeAdapter(DiscoveryDecision)


def _normalize_openai_strict_schema(value: Any) -> Any:
    """Keep Pydantic validation while emitting OpenAI's JSON Schema subset."""

    if isinstance(value, dict):
        one_of = value.pop("oneOf", None)
        if one_of is not None:
            value["anyOf"] = one_of
        value.pop("discriminator", None)
        value.pop("default", None)
        for nested in value.values():
            _normalize_openai_strict_schema(nested)
    elif isinstance(value, list):
        for nested in value:
            _normalize_openai_strict_schema(nested)
    return value


class DiscoveryDecisionEnvelope(BaseModel):
    """Object-root wrapper used by strict structured-output providers."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: DiscoveryDecision

    @classmethod
    def __get_pydantic_json_schema__(
        cls,
        core_schema: Any,
        handler: Any,
    ) -> dict[str, Any]:
        schema = handler(core_schema)
        return _normalize_openai_strict_schema(schema)


class ObservationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str
    title: str
    visible_text: str = Field(max_length=4_000)
    controls: tuple[ObservedControl, ...] = ()
    dialogs: tuple[ObservedDialog, ...] = ()
    headings: tuple[str, ...] = ()

    @classmethod
    def from_surface(cls, observation: SurfaceObservation) -> "ObservationSummary":
        return cls(
            url=observation.url,
            title=observation.title,
            visible_text=observation.visible_text[:4_000],
            controls=observation.controls[:50],
            dialogs=observation.dialogs[:10],
            headings=observation.headings[:20],
        )

    def fingerprint(self) -> str:
        return sha256(self.model_dump_json().encode("utf-8")).hexdigest()


class ExecutionStatus(StrEnum):
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


class ActionExecution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: ExecutionStatus
    locator_used: LocatorResolutionEvidence | None = None
    read_text: str | None = Field(default=None, max_length=4_000)
    resulting_url: str | None = None
    error_type: str | None = None
    error_message: str | None = Field(default=None, max_length=2_000)


class RecentAction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    step: int = Field(ge=1)
    action: str
    reason: str
    status: ExecutionStatus
    locator_used: LocatorResolutionEvidence | None = None
    read_text: str | None = Field(default=None, max_length=1_000)
    error_type: str | None = None


class DiscoveryDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    goal: DiscoveryGoal
    step: int = Field(ge=1)
    application_origin: str
    observation: ObservationSummary
    recent_history: tuple[RecentAction, ...] = ()
    allowed_actions: tuple[str, ...] = (
        "navigate",
        "click",
        "fill",
        "read",
        "wait",
        "finish",
        "escalate",
    )


class TokenUsage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)

    def plus(self, other: "TokenUsage") -> "TokenUsage":
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            cached_input_tokens=(
                self.cached_input_tokens + other.cached_input_tokens
            ),
            output_tokens=self.output_tokens + other.output_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
        )


class LLMDecisionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: DiscoveryDecision
    model: str
    usage: TokenUsage = Field(default_factory=TokenUsage)


class DiscoveryTranscriptStep(BaseModel):
    """Evidence from discovery; intentionally not a reusable capability."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    step: int = Field(ge=1)
    observation_summary: ObservationSummary
    decision: DiscoveryDecision | None = None
    execution: ActionExecution
    policy_decision: PolicyDecision | None = None
    model_error: str | None = Field(default=None, max_length=2_000)
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


class DiscoveryStatus(StrEnum):
    SUCCESS = "success"
    STUCK = "stuck"
    TIMEOUT = "timeout"
    SURFACE_FAILURE = "surface_failure"
    MODEL_FAILURE = "model_failure"
    POLICY_BLOCKED = "policy_blocked"
    ESCALATION_REQUIRED = "escalation_required"


class DiscoveryResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: DiscoveryStatus
    goal: str
    steps_executed: int = Field(ge=0)
    outputs: dict[str, str] = Field(default_factory=dict)
    transcript_path: str
    final_url: str | None = None
    reason: str
    model: str | None = None
    usage: TokenUsage = Field(default_factory=TokenUsage)
    screenshot_path: str | None = None
