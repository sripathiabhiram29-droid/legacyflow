"""Typed requests, decisions, and configuration for safety policy."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from surface.models import LocatorBundle, TargetLocator


class PolicyDecisionType(StrEnum):
    ALLOW = "allow"
    BLOCK = "block"
    REQUIRE_CONFIRMATION = "require_confirmation"


class PolicySource(StrEnum):
    DISCOVERY = "discovery"
    REPLAY = "replay"


class PolicyRiskClass(StrEnum):
    READ_ONLY = "read_only"
    REVERSIBLE_WRITE = "reversible_write"
    IRREVERSIBLE = "irreversible"


class PolicyConfig(BaseModel):
    """Small reviewable allowlist and risk-decision table."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    allowed_origins: tuple[str, ...] = Field(min_length=1)
    allow_any_loopback_port: bool = False
    allowed_route_prefixes: tuple[str, ...] = Field(min_length=1)
    allowed_actions: tuple[str, ...] = Field(min_length=1)
    risk_decisions: dict[PolicyRiskClass, PolicyDecisionType]

    @field_validator("allowed_route_prefixes")
    @classmethod
    def routes_start_with_slash(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(not value.startswith("/") for value in values):
            raise ValueError("allowed route prefixes must start with /")
        return values

    @field_validator("risk_decisions")
    @classmethod
    def all_risks_are_configured(
        cls,
        values: dict[PolicyRiskClass, PolicyDecisionType],
    ) -> dict[PolicyRiskClass, PolicyDecisionType]:
        missing = set(PolicyRiskClass) - values.keys()
        if missing:
            raise ValueError(
                "missing risk decisions: "
                + ", ".join(sorted(item.value for item in missing))
            )
        return values


class PolicyActionRequest(BaseModel):
    """Safe action metadata; form values and page contents are excluded."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: PolicySource
    action: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=1, max_length=2_000)
    declared_risk: PolicyRiskClass = PolicyRiskClass.READ_ONLY
    step_id: str | None = Field(default=None, max_length=150)
    capability_id: str | None = Field(default=None, max_length=200)
    target: LocatorBundle | TargetLocator | None = None


class PolicyDecision(BaseModel):
    """Explicit allow, block, or confirmation result with audit context."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["policy_decision"] = "policy_decision"
    decision: PolicyDecisionType
    rule_id: str = Field(min_length=1, max_length=150)
    reason: str = Field(min_length=1, max_length=500)
    risk: PolicyRiskClass
    action: str
    source: PolicySource
    step_id: str | None = None
    origin: str
    route: str
    target: LocatorBundle | TargetLocator | None = None
