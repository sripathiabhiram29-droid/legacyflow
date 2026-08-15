"""Validate replay inputs and resolve typed parameter references."""

from decimal import Decimal

from capability.models import DataType, LiteralValue, ParameterReference, StepValue
from capability.schema import CapabilityArtifact
from replay.errors import ReplayValidationError
from replay.models import ReplayInvocation, ReplayParameterValue


def _matches_type(value: ReplayParameterValue, data_type: DataType) -> bool:
    if data_type in {DataType.STRING, DataType.CURRENCY}:
        return isinstance(value, str)
    if data_type == DataType.INTEGER:
        return isinstance(value, int) and not isinstance(value, bool)
    if data_type == DataType.DECIMAL:
        return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
    if data_type == DataType.BOOLEAN:
        return isinstance(value, bool)
    return False


def validate_invocation(
    capability: CapabilityArtifact,
    invocation: ReplayInvocation,
) -> None:
    """Reject contract mismatches before any surface resource is launched."""

    supplied = set(invocation.parameters)
    declared = set(capability.inputs)
    missing = {
        name
        for name, definition in capability.inputs.items()
        if definition.required and name not in supplied
    }
    if missing:
        raise ReplayValidationError(
            "missing required inputs: " + ", ".join(sorted(missing))
        )

    unknown = supplied - declared
    if unknown:
        raise ReplayValidationError(
            "unknown inputs: " + ", ".join(sorted(unknown))
        )

    wrong_types = [
        f"{name} (expected {capability.inputs[name].type.value})"
        for name, value in invocation.parameters.items()
        if not _matches_type(value, capability.inputs[name].type)
    ]
    if wrong_types:
        raise ReplayValidationError(
            "inputs have incompatible types: " + ", ".join(sorted(wrong_types))
        )


def resolve_step_value(
    value: StepValue,
    parameters: dict[str, ReplayParameterValue],
) -> str:
    """Resolve a literal or declared parameter to the Surface fill value."""

    if isinstance(value, LiteralValue):
        return value.value
    if not isinstance(value, ParameterReference):
        raise ReplayValidationError("unsupported step value")
    if value.parameter not in parameters:
        raise ReplayValidationError(
            f"missing parameter referenced by action: {value.parameter}"
        )
    resolved = parameters[value.parameter]
    if isinstance(resolved, bool):
        return "true" if resolved else "false"
    return str(resolved)
