"""JSONL persistence for discovery evidence, never capability artifacts."""

import json
from pathlib import Path
from typing import Callable

from discovery.models import DiscoveryTranscriptStep
from policy.redaction import redact_sensitive


StepCallback = Callable[[DiscoveryTranscriptStep], None]


class DiscoveryTranscriptWriter:
    def __init__(
        self,
        path: str | Path,
        *,
        on_step: StepCallback | None = None,
    ) -> None:
        self.path = Path(path).expanduser().resolve()
        self.on_step = on_step

    def reset(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("", encoding="utf-8")

    def append(self, step: DiscoveryTranscriptStep) -> None:
        with self.path.open("a", encoding="utf-8") as transcript:
            safe_step = redact_sensitive(step.model_dump(mode="json"))
            transcript.write(json.dumps(safe_step, separators=(",", ":")))
            transcript.write("\n")
        if self.on_step is not None:
            self.on_step(step)
