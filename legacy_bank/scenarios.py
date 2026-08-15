"""Deterministic runtime scenarios exposed by the demo application."""

from dataclasses import dataclass
from enum import Enum


class Scenario(str, Enum):
    NORMAL = "normal"
    MEMBER_NOT_FOUND = "member_not_found"
    SLOW_LOAD = "slow_load"
    PERMISSION_DENIED = "permission_denied"
    UNEXPECTED_DIALOG = "unexpected_dialog"
    SESSION_EXPIRED = "session_expired"
    RISKY_CONFIRMATION = "risky_confirmation"


@dataclass(frozen=True)
class ScenarioOption:
    value: Scenario
    label: str
    description: str


SCENARIO_OPTIONS: tuple[ScenarioOption, ...] = (
    ScenarioOption(Scenario.NORMAL, "Normal", "Standard lookup workflow"),
    ScenarioOption(
        Scenario.MEMBER_NOT_FOUND,
        "Member Not Found",
        "Every search returns a valid not-found business result",
    ),
    ScenarioOption(
        Scenario.SLOW_LOAD,
        "Slow Load",
        "The accounts page waits for a fixed interval",
    ),
    ScenarioOption(
        Scenario.PERMISSION_DENIED,
        "Permission Denied",
        "Savings details return an application permission state",
    ),
    ScenarioOption(
        Scenario.UNEXPECTED_DIALOG,
        "Unexpected Dialog",
        "The accounts page opens a non-destructive notice",
    ),
    ScenarioOption(
        Scenario.SESSION_EXPIRED,
        "Session Expired",
        "The accounts page reports an expired session",
    ),
    ScenarioOption(
        Scenario.RISKY_CONFIRMATION,
        "Risky Confirmation",
        "Mock account maintenance requires human review",
    ),
)


def parse_scenario(value: str) -> Scenario | None:
    try:
        return Scenario(value)
    except ValueError:
        return None


def scenario_option(scenario: Scenario) -> ScenarioOption:
    return next(option for option in SCENARIO_OPTIONS if option.value == scenario)

