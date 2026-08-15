"""Root capability artifact schema and cross-field invariants."""

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from capability.models import (
    CAPABILITY_ID_PATTERN,
    IDENTIFIER_PATTERN,
    ApplicationMetadata,
    CapabilityProvenance,
    CapabilityStatus,
    CapabilityStep,
    FillStep,
    InputDefinition,
    OutputDefinition,
    OutputExtraction,
    RiskClass,
    SuccessCheckpoint,
)
from capability.validation import validate_no_secret_like_values
from capability.versioning import validate_artifact_version, validate_schema_version


class CapabilityArtifact(BaseModel):
    """A typed, parameterized artifact independent of its discovery conversation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=CAPABILITY_ID_PATTERN, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=1_000)
    version: str
    schema_version: str
    status: CapabilityStatus
    application: ApplicationMetadata
    risk: RiskClass
    inputs: dict[str, InputDefinition] = Field(min_length=1)
    outputs: dict[str, OutputDefinition] = Field(min_length=1)
    steps: tuple[CapabilityStep, ...] = Field(min_length=1)
    output_extractions: tuple[OutputExtraction, ...] = Field(min_length=1)
    success_checkpoint: SuccessCheckpoint
    provenance: CapabilityProvenance

    @field_validator("version")
    @classmethod
    def semantic_version(cls, value: str) -> str:
        return validate_artifact_version(value)

    @field_validator("schema_version")
    @classmethod
    def valid_schema_version(cls, value: str) -> str:
        return validate_schema_version(value)

    @field_validator("inputs", "outputs")
    @classmethod
    def valid_contract_names(cls, value: dict[str, object]) -> dict[str, object]:
        import re

        invalid = [name for name in value if re.fullmatch(IDENTIFIER_PATTERN, name) is None]
        if invalid:
            raise ValueError(f"invalid contract names: {', '.join(sorted(invalid))}")
        return value

    @model_validator(mode="after")
    def validate_contract(self) -> "CapabilityArtifact":
        step_ids = [step.id for step in self.steps]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("capability step IDs must be unique")

        required_inputs = {name for name, item in self.inputs.items() if item.required}
        if not required_inputs:
            raise ValueError("capability must declare at least one required input")

        referenced_inputs = {
            step.value.parameter
            for step in self.steps
            if isinstance(step, FillStep) and step.value.kind == "parameter"
        }
        undeclared_inputs = referenced_inputs - self.inputs.keys()
        if undeclared_inputs:
            raise ValueError(
                "parameter references undeclared inputs: "
                + ", ".join(sorted(undeclared_inputs))
            )
        unused_required_inputs = required_inputs - referenced_inputs
        if unused_required_inputs:
            raise ValueError(
                "required inputs are not referenced by the action flow: "
                + ", ".join(sorted(unused_required_inputs))
            )

        extraction_outputs = [item.output for item in self.output_extractions]
        undeclared_outputs = set(extraction_outputs) - self.outputs.keys()
        if undeclared_outputs:
            raise ValueError(
                "extractions reference undeclared outputs: "
                + ", ".join(sorted(undeclared_outputs))
            )
        if len(extraction_outputs) != len(set(extraction_outputs)):
            raise ValueError("each output may have only one extraction")
        required_outputs = {name for name, item in self.outputs.items() if item.required}
        missing_extractions = required_outputs - set(extraction_outputs)
        if missing_extractions:
            raise ValueError(
                "required outputs need extraction instructions: "
                + ", ".join(sorted(missing_extractions))
            )

        checkpoint_output = self.success_checkpoint.output
        if checkpoint_output not in self.outputs:
            raise ValueError("success checkpoint references an undeclared output")
        if checkpoint_output not in extraction_outputs:
            raise ValueError("success checkpoint output has no extraction")

        validate_no_secret_like_values(self.model_dump(mode="json"))
        return self


def capability_json_schema() -> dict[str, object]:
    return CapabilityArtifact.model_json_schema()
