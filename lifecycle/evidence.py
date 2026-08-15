"""Safe JSON evidence writing for validation and approval records."""

import json
from pathlib import Path

from pydantic import BaseModel

from policy.redaction import redact_sensitive


def write_lifecycle_evidence(path: str | Path, record: BaseModel) -> Path:
    destination = Path(path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    safe = redact_sensitive(record.model_dump(mode="json"))
    destination.write_text(json.dumps(safe, indent=2) + "\n", encoding="utf-8")
    return destination
