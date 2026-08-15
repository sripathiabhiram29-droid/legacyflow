from datetime import datetime

from pydantic import ValidationError
import pytest

from surface.locators import ordered_locators
from surface.models import (
    ControlKind,
    LocatorBundle,
    LocatorStrategy,
    ObservedControl,
    SurfaceObservation,
    TargetLocator,
)


def test_valid_role_locator_construction() -> None:
    locator = TargetLocator(
        strategy=LocatorStrategy.ROLE,
        role="button",
        value="Search Member",
    )

    assert locator.strategy == LocatorStrategy.ROLE
    assert locator.role == "button"
    assert locator.value == "Search Member"
    assert locator.exact is True


def test_locator_bundle_preserves_fallback_order() -> None:
    primary = TargetLocator(
        strategy=LocatorStrategy.ROLE,
        role="button",
        value="Search Member",
    )
    label_fallback = TargetLocator(
        strategy=LocatorStrategy.LABEL,
        value="Member ID:",
    )
    css_fallback = TargetLocator(
        strategy=LocatorStrategy.CSS,
        value="#member-id",
    )
    bundle = LocatorBundle(
        primary=primary,
        fallbacks=(label_fallback, css_fallback),
    )

    assert ordered_locators(bundle) == (
        primary,
        label_fallback,
        css_fallback,
    )
    serialized = bundle.model_dump(mode="json")
    assert serialized["fallbacks"][0]["strategy"] == "label"
    assert serialized["fallbacks"][1]["strategy"] == "css"


@pytest.mark.parametrize(
    "definition",
    [
        {"strategy": "role", "value": "Search Member"},
        {"strategy": "label", "role": "textbox", "value": "Member ID"},
        {"strategy": "css", "value": "   "},
        {"strategy": "unknown", "value": "anything"},
    ],
)
def test_invalid_locator_definitions_are_rejected(
    definition: dict[str, str],
) -> None:
    with pytest.raises(ValidationError):
        TargetLocator.model_validate(definition)


def test_observation_serializes_without_raw_dom() -> None:
    observation = SurfaceObservation(
        url="http://127.0.0.1:8000/riverbank/search",
        title="Member Search - RiverBank Credit Union",
        visible_text="Member Search Member ID Search Member",
        controls=(
            ObservedControl(
                kind=ControlKind.TEXT_INPUT,
                role="textbox",
                name="Member ID:",
                label="Member ID:",
                enabled=True,
                visible=True,
            ),
        ),
        headings=("Member Search",),
    )

    serialized = observation.model_dump(mode="json")
    assert serialized["controls"][0]["kind"] == "text_input"
    assert serialized["headings"] == ["Member Search"]
    assert "html" not in serialized
    assert datetime.fromisoformat(serialized["timestamp"]).tzinfo is not None

