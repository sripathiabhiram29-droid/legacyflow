"""Focused artifact validation helpers, including obvious secret rejection."""

import re
from typing import Any


_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(
        r"(?i)\b(?:authorization|proxy-authorization|cookie|set-cookie|"
        r"openai[_-]?api[_-]?key|api[_-]?key|access[_-]?token|"
        r"refresh[_-]?token|password|secret)\b\s*[:=]"
    ),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~-]{8,}"),
)


def validate_no_secret_like_values(value: Any, *, path: str = "artifact") -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            validate_no_secret_like_values(nested, path=f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, nested in enumerate(value):
            validate_no_secret_like_values(nested, path=f"{path}[{index}]")
        return
    if not isinstance(value, str):
        return
    if any(pattern.search(value) for pattern in _SECRET_PATTERNS):
        raise ValueError(f"secret-like value is not allowed at {path}")


def validate_artifact(artifact: Any) -> Any:
    """Revalidate a complete artifact without creating an import cycle."""

    from capability.schema import CapabilityArtifact

    return CapabilityArtifact.model_validate(artifact.model_dump(mode="json"))
