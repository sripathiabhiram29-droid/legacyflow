"""Human-readable capability JSON and typed discovery-transcript loading."""

from pathlib import Path

from capability.schema import CapabilityArtifact
from capability.validation import validate_artifact
from capability.versioning import artifact_filename
from discovery.models import DiscoveryTranscriptStep


def load_discovery_transcript(
    path: str | Path,
) -> tuple[DiscoveryTranscriptStep, ...]:
    source = Path(path).expanduser().resolve()
    lines = [line for line in source.read_text(encoding="utf-8").splitlines() if line]
    if not lines:
        raise ValueError("discovery transcript is empty")
    return tuple(DiscoveryTranscriptStep.model_validate_json(line) for line in lines)


def capability_path(
    directory: str | Path,
    *,
    capability_id: str,
    version: str,
) -> Path:
    return Path(directory) / artifact_filename(capability_id, version)


def save_capability_artifact(
    artifact: CapabilityArtifact,
    path: str | Path,
) -> Path:
    validated = validate_artifact(artifact)
    destination = Path(path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        validated.model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )
    return destination


def load_capability_artifact(path: str | Path) -> CapabilityArtifact:
    source = Path(path).expanduser().resolve()
    return CapabilityArtifact.model_validate_json(source.read_text(encoding="utf-8"))
