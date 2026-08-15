"""Load and validate the human-readable default policy document."""

import json
from pathlib import Path

from pydantic import ValidationError

from policy.errors import PolicyConfigurationError
from policy.models import PolicyConfig


DEFAULT_POLICY_PATH = Path(__file__).with_name("default_policy.json")


def load_policy_config(path: str | Path = DEFAULT_POLICY_PATH) -> PolicyConfig:
    source = Path(path).expanduser().resolve()
    try:
        return PolicyConfig.model_validate_json(source.read_text(encoding="utf-8"))
    except (OSError, ValidationError, json.JSONDecodeError) as error:
        raise PolicyConfigurationError(
            f"invalid policy configuration at {source}: {error}"
        ) from error
