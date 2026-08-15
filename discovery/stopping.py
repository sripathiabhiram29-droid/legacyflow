"""Finite limits and deterministic stuck detection for discovery."""

from pydantic import BaseModel, ConfigDict, Field

from discovery.models import DiscoveryDecision, ObservationSummary


class DiscoveryLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_steps: int = Field(default=15, ge=1, le=100)
    overall_timeout_seconds: float = Field(default=120, gt=0, le=600)
    repeated_failed_action_limit: int = Field(default=3, ge=2, le=10)
    unchanged_observation_limit: int = Field(default=4, ge=2, le=10)
    invalid_decision_limit: int = Field(default=2, ge=1, le=10)
    recent_history_limit: int = Field(default=5, ge=1, le=20)


class StuckDetector:
    def __init__(self, limits: DiscoveryLimits) -> None:
        self.limits = limits
        self._last_observation: str | None = None
        self._same_observation_count = 0
        self._last_failed_action: str | None = None
        self._same_failed_action_count = 0

    def observe(self, observation: ObservationSummary) -> bool:
        fingerprint = observation.fingerprint()
        if fingerprint == self._last_observation:
            self._same_observation_count += 1
        else:
            self._last_observation = fingerprint
            self._same_observation_count = 1
        return (
            self._same_observation_count
            >= self.limits.unchanged_observation_limit
        )

    def record_failed_action(self, decision: DiscoveryDecision) -> bool:
        fingerprint = decision.model_dump_json()
        if fingerprint == self._last_failed_action:
            self._same_failed_action_count += 1
        else:
            self._last_failed_action = fingerprint
            self._same_failed_action_count = 1
        return (
            self._same_failed_action_count
            >= self.limits.repeated_failed_action_limit
        )

    def record_success(self) -> None:
        self._last_failed_action = None
        self._same_failed_action_count = 0
