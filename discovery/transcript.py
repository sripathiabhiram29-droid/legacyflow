"""JSONL persistence for discovery evidence, never capability artifacts."""

from pathlib import Path
from typing import Callable

from discovery.models import DiscoveryTranscriptStep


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
            transcript.write(step.model_dump_json())
            transcript.write("\n")
        if self.on_step is not None:
            self.on_step(step)

