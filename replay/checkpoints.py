"""Deterministic verification of capability success checkpoints."""

from capability.models import OutputAvailableCheckpoint, OutputExtraction
from replay.errors import ReplayCheckpointError
from surface.base import Surface
from surface.models import LocatorResolutionEvidence


async def verify_output_available(
    surface: Surface,
    checkpoint: OutputAvailableCheckpoint,
    outputs: dict[str, str],
    extractions: tuple[OutputExtraction, ...],
) -> LocatorResolutionEvidence | None:
    value = outputs.get(checkpoint.output)
    if value is None or not value.strip():
        raise ReplayCheckpointError(
            f"required output is unavailable: {checkpoint.output}"
        )

    if not checkpoint.require_target_visible:
        return None

    extraction = next(
        (item for item in extractions if item.output == checkpoint.output),
        None,
    )
    if extraction is None:
        raise ReplayCheckpointError(
            f"checkpoint output has no extraction target: {checkpoint.output}"
        )
    wait_result = await surface.wait_for(extraction.target)
    if not wait_result.visible:
        raise ReplayCheckpointError(
            f"extraction target is not visible: {checkpoint.output}"
        )
    return wait_result.resolution
