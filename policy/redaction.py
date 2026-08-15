"""Focused recursive redaction for obvious secrets in logs and evidence."""

from collections.abc import Mapping, Sequence
import re
from typing import Any


REDACTED = "[REDACTED]"
_SENSITIVE_KEY = re.compile(
    r"(?i)^(?:api[_-]?key|authorization|token|access[_-]?token|"
    r"refresh[_-]?token|password|cookie|set[_-]?cookie|secret)$"
)
_SENSITIVE_TARGET = re.compile(
    r"(?i)(?:api[_ -]?key|authorization|token|password|cookie|secret)"
)


def redact_sensitive(value: Any) -> Any:
    if isinstance(value, Mapping):
        redacted: dict[str, Any] = {}
        for key, nested in value.items():
            key_text = str(key)
            redacted[key_text] = (
                REDACTED
                if _SENSITIVE_KEY.fullmatch(key_text)
                else redact_sensitive(nested)
            )

        if value.get("action") == "fill" and "value" in value:
            target = value.get("target")
            if _SENSITIVE_TARGET.search(str(target or "")):
                redacted["value"] = REDACTED
        return redacted
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [redact_sensitive(item) for item in value]
    return value
