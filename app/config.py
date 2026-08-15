"""Runtime settings for the local LegacyFlow application."""

from dataclasses import dataclass
import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent


def _configured_slow_load_seconds() -> float:
    raw_value = os.getenv("LEGACYFLOW_SLOW_LOAD_SECONDS", "2.5")
    try:
        value = float(raw_value)
    except ValueError as exc:
        raise ValueError("LEGACYFLOW_SLOW_LOAD_SECONDS must be a number") from exc
    if not 2 <= value <= 3:
        raise ValueError("LEGACYFLOW_SLOW_LOAD_SECONDS must be between 2 and 3")
    return value


@dataclass(frozen=True)
class Settings:
    application_name: str = "LegacyCore Banking Platform"
    slow_load_seconds: float = _configured_slow_load_seconds()


settings = Settings()
