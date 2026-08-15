"""JSON-backed local capability status catalog; no database required."""

import json
from pathlib import Path

from lifecycle.models import CapabilityStatusRecord
from policy.redaction import redact_sensitive


class CapabilityCatalog:
    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory).expanduser().resolve()

    def path_for(self, capability_id: str, artifact_version: str) -> Path:
        safe_id = capability_id.replace("/", "_")
        return self.directory / f"{safe_id}.v{artifact_version}.status.json"

    def save(self, record: CapabilityStatusRecord) -> Path:
        destination = self.path_for(record.capability_id, record.artifact_version)
        destination.parent.mkdir(parents=True, exist_ok=True)
        safe = redact_sensitive(record.model_dump(mode="json"))
        destination.write_text(json.dumps(safe, indent=2) + "\n", encoding="utf-8")
        return destination

    def load(
        self,
        capability_id: str,
        artifact_version: str,
    ) -> CapabilityStatusRecord:
        path = self.path_for(capability_id, artifact_version)
        return CapabilityStatusRecord.model_validate_json(path.read_text())
