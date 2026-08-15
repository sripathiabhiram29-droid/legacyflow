"""Typed building blocks for reviewable capability artifacts."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, field_validator

from capability.versioning import (
    validate_artifact_version,
    validate_schema_version,
)
from surface.models import LocatorBundle, LocatorResolutionEvidence


IDENTIFIER_PATTERN = r"^[a-z][a-z0-9_]*$"
STEP_ID_PATTERN = r"^[a-z][a-z0-9-]*$"
CAPABILITY_ID_PATTERN = r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)+$"


class CapabilityStatus(StrEnum):
    DRAFT = "draft"


class RiskClass(StrEnum):
    READ_ONLY = "read_only"
    REVERSIBLE_WRITE = "reversible_write"
    IRREVERSIBLE = "irreversible"


class DataType(StrEnum):
    STRING = "string"
    CURRENCY = "currency"
    INTEGER = "integer"
    DECIMAL = "decimal"
    BOOLEAN = "boolean"


class CapabilityMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=CAPABILITY_ID_PATTERN, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=1_000)
    version: str
    schema_version: str
    status: CapabilityStatus = CapabilityStatus.DRAFT

    @field_validator("version")
    @classmethod
    def semantic_version(cls, value: str) -> str:
        return validate_artifact_version(value)

    @field_validator("schema_version")
    @classmethod
    def valid_schema_version(cls, value: str) -> str:
        return validate_schema_version(value)


class ApplicationMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    vendor: str = Field(min_length=1, max_length=200)
    product: str = Field(min_length=1, max_length=200)
    surface_type: Literal["web"] = "web"
    tenant: str | None = Field(default=None, max_length=200)
    version_hint: str | None = Field(default=None, max_length=100)


class InputDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: DataType
    required: bool
    description: str = Field(min_length=1, max_length=500)


class OutputDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: DataType
    required: bool
    description: str = Field(min_length=1, max_length=500)


class ParameterReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["parameter"] = "parameter"
    parameter: str = Field(pattern=IDENTIFIER_PATTERN, max_length=100)


class LiteralValue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["literal"] = "literal"
    value: str = Field(max_length=2_000)


StepValue: TypeAlias = Annotated[
    ParameterReference | LiteralValue,
    Field(discriminator="kind"),
]


class _StepBase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=STEP_ID_PATTERN, max_length=150)
    description: str = Field(min_length=1, max_length=500)
    risk: RiskClass | None = None


class NavigateStep(_StepBase):
    action: Literal["navigate"]
    url: str = Field(min_length=1, max_length=2_000)


class ClickStep(_StepBase):
    action: Literal["click"]
    target: LocatorBundle
    selected_during_discovery: LocatorResolutionEvidence


class FillStep(_StepBase):
    action: Literal["fill"]
    target: LocatorBundle
    selected_during_discovery: LocatorResolutionEvidence
    value: StepValue


class ReadStep(_StepBase):
    action: Literal["read"]
    target: LocatorBundle
    selected_during_discovery: LocatorResolutionEvidence


class WaitStep(_StepBase):
    action: Literal["wait"]
    target: LocatorBundle
    selected_during_discovery: LocatorResolutionEvidence


CapabilityStep: TypeAlias = Annotated[
    NavigateStep | ClickStep | FillStep | ReadStep | WaitStep,
    Field(discriminator="action"),
]


class ReadTextExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    output: str = Field(pattern=IDENTIFIER_PATTERN, max_length=100)
    operation: Literal["read_text"] = "read_text"
    target: LocatorBundle


class TableCellTextExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    output: str = Field(pattern=IDENTIFIER_PATTERN, max_length=100)
    operation: Literal["table_cell_text"] = "table_cell_text"
    target: LocatorBundle
    row_column: str = Field(min_length=1, max_length=200)
    row_value: str = Field(min_length=1, max_length=500)
    value_column: str = Field(min_length=1, max_length=200)


OutputExtraction: TypeAlias = Annotated[
    ReadTextExtraction | TableCellTextExtraction,
    Field(discriminator="operation"),
]


class OutputAvailableCheckpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["output_available"] = "output_available"
    output: str = Field(pattern=IDENTIFIER_PATTERN, max_length=100)
    require_target_visible: bool = True


SuccessCheckpoint: TypeAlias = Annotated[
    OutputAvailableCheckpoint,
    Field(discriminator="type"),
]


class CapabilityProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    created_from: Literal["successful_discovery"] = "successful_discovery"
    created_at: datetime
    discovery_model: str = Field(min_length=1, max_length=100)
    discovery_target: str = Field(min_length=1, max_length=2_000)
    source_transcript_path: str = Field(min_length=1, max_length=2_000)
    source_screenshot_path: str | None = Field(default=None, max_length=2_000)
