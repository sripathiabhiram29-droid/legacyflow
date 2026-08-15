"""Deliberate action-value parameterization for discovered inputs."""

from pydantic import BaseModel, ConfigDict, Field

from capability.models import (
    IDENTIFIER_PATTERN,
    InputDefinition,
    LiteralValue,
    ParameterReference,
    StepValue,
)


class ParameterizationError(ValueError):
    pass


class DiscoveredInput(BaseModel):
    """An in-memory binding; discovered_value is never part of the artifact."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=IDENTIFIER_PATTERN, max_length=100)
    discovered_value: str = Field(min_length=1, max_length=4_000)
    definition: InputDefinition


def input_definitions(inputs: tuple[DiscoveredInput, ...]) -> dict[str, InputDefinition]:
    names = [item.name for item in inputs]
    if len(names) != len(set(names)):
        raise ParameterizationError("discovered input names must be unique")
    return {item.name: item.definition for item in inputs}


def parameterize_action_value(
    value: str,
    inputs: tuple[DiscoveredInput, ...],
) -> StepValue:
    matches = [item for item in inputs if item.discovered_value == value]
    if len(matches) > 1:
        raise ParameterizationError(
            "a discovered action value maps to more than one declared input"
        )
    if matches:
        return ParameterReference(parameter=matches[0].name)
    return LiteralValue(value=value)
