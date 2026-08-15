"""Typed invocation and finite runtime configuration for deterministic replay."""

from pathlib import Path
from typing import TypeAlias

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field


ReplayParameterValue: TypeAlias = str | int | float | bool


class ReplayInvocation(BaseModel):
    """One request to execute a saved capability against a target surface."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    capability_path: Path
    parameters: dict[str, ReplayParameterValue] = Field(default_factory=dict)
    target_url: AnyHttpUrl


class ReplayExecutorConfig(BaseModel):
    """Bounded execution settings and evidence destinations."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    evidence_path: Path
    final_screenshot_path: Path
    handoff_before_screenshot_path: Path | None = None
    handoff_after_screenshot_path: Path | None = None
    overall_timeout_seconds: float = Field(default=60.0, ge=1.0, le=300.0)
    recovery_attempt_limit: int = Field(default=1, ge=0, le=3)
