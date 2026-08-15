"""Small, explicit version contracts for capability artifacts."""

import re


SEMANTIC_VERSION_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
SCHEMA_VERSION_PATTERN = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def validate_artifact_version(value: str) -> str:
    if not SEMANTIC_VERSION_PATTERN.fullmatch(value):
        raise ValueError("artifact version must be semantic, for example 1.0.0")
    return value


def validate_schema_version(value: str) -> str:
    if not SCHEMA_VERSION_PATTERN.fullmatch(value):
        raise ValueError("schema version must use major.minor, for example 1.0")
    return value


def artifact_major_version(value: str) -> int:
    validate_artifact_version(value)
    return int(value.split(".", 1)[0])


def artifact_filename(capability_id: str, version: str) -> str:
    return f"{capability_id}.v{artifact_major_version(version)}.json"
