"""Structured replay outcomes and append-only JSONL evidence."""

from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from replay.models import ReplayParameterValue
from surface.models import LocatorBundle, LocatorResolutionEvidence, TargetLocator


class ReplayStatus(StrEnum):
    SUCCESS = "success"
    VALIDATION_FAILURE = "validation_failure"
    SURFACE_FAILURE = "surface_failure"
    EXTRACTION_FAILURE = "extraction_failure"
    CHECKPOINT_FAILURE = "checkpoint_failure"


class EvidenceStatus(StrEnum):
    SUCCESS = "success"
    FAILURE = "failure"


class LocatorAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fallback_index: int = Field(ge=0)
    locator: TargetLocator


class ReplayFailure(BaseModel):
    """Safe technical failure details suitable for CLI output and evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    failure_type: str
    message: str = Field(max_length=1_000)
    step_id: str | None = None
    action: str | None = None
    expected_target: LocatorBundle | None = None
    locator_attempts: tuple[LocatorAttempt, ...] = ()
    current_url: str | None = None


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
    status: ReplayStatus
    capability_id: str
    capability_version: str
    outputs: dict[str, str] = Field(default_factory=dict)
    steps_executed: int = Field(ge=0)
    llm_calls: Literal[0] = 0
    screenshot_path: str | None = None
    failure: ReplayFailure | None = None


class ReplayResult(BaseModel):
    """Complete typed result returned by the executor and printed by the CLI."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: ReplayStatus
    capability_id: str
    capability_version: str
    parameters: dict[str, ReplayParameterValue] = Field(default_factory=dict)
    outputs: dict[str, str] = Field(default_factory=dict)
    steps_executed: int = Field(ge=0)
    llm_calls: Literal[0] = 0
    evidence_path: str
    screenshot_path: str | None = None
    failure: ReplayFailure | None = None

    def evidence_summary(self) -> ReplaySummaryEvidence:
        return ReplaySummaryEvidence(
            status=self.status,
            capability_id=self.capability_id,
            capability_version=self.capability_version,
            outputs=self.outputs,
            steps_executed=self.steps_executed,
            screenshot_path=self.screenshot_path,
            failure=self.failure,
        )


class ReplayEvidenceWriter:
    """Write one validated evidence model per line without browser internals."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()

    def reset(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("", encoding="utf-8")

    def append(self, record: BaseModel) -> None:
        with self.path.open("a", encoding="utf-8") as evidence:
            evidence.write(record.model_dump_json())
            evidence.write("\n")
