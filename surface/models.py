"""Serializable models shared by surface implementations and their callers."""

from datetime import datetime, timezone
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class LocatorStrategy(StrEnum):
    """Surface-independent ways to describe an interaction target."""

    ROLE = "role"
    LABEL = "label"
    PLACEHOLDER = "placeholder"
    TEXT = "text"
    CSS = "css"


class ControlKind(StrEnum):
    LINK = "link"
    BUTTON = "button"
    TEXT_INPUT = "text_input"
    SELECT = "select"
    TEXTAREA = "textarea"
    CONTROL = "control"


class TargetLocator(BaseModel):
    """A portable locator description, not a browser selector object."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    strategy: LocatorStrategy
    value: str = Field(min_length=1, max_length=500)
    role: str | None = Field(default=None, min_length=1, max_length=100)
    exact: bool = Field(default_factory=lambda: True)

    @field_validator("value", "role", mode="before")
    @classmethod
    def strip_locator_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @model_validator(mode="after")
    def validate_role_usage(self) -> "TargetLocator":
        if self.strategy == LocatorStrategy.ROLE and self.role is None:
            raise ValueError("role is required for the role locator strategy")
        if self.strategy != LocatorStrategy.ROLE and self.role is not None:
            raise ValueError("role may only be supplied for the role locator strategy")
        return self


class LocatorBundle(BaseModel):
    """A deterministic primary locator followed by ordered fallbacks."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    primary: TargetLocator
    fallbacks: tuple[TargetLocator, ...] = ()

    def ordered(self) -> tuple[TargetLocator, ...]:
        return (self.primary, *self.fallbacks)


class LocatorResolutionEvidence(BaseModel):
    """Records the exact locator selected by a surface action."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    selected_strategy: LocatorStrategy
    selected_value: str
    selected_role: str | None = None
    fallback_index: int = Field(ge=0)


class ObservedControl(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: ControlKind
    role: str | None = None
    name: str | None = None
    text: str | None = None
    label: str | None = None
    value: str | None = None
    enabled: bool
    visible: bool


class ObservedDialog(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    role: str = "dialog"
    name: str | None = None
    text: str
    visible: bool = True


class ObservedApplicationState(BaseModel):
    """A machine-readable, visible application state exposed by the UI."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str = Field(min_length=1, max_length=200)
    role: str | None = Field(default=None, max_length=100)
    visible: bool = True


class SurfaceObservation(BaseModel):
    """A bounded, useful view of a surface without exposing raw page markup."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str
    title: str
    visible_text: str
    controls: tuple[ObservedControl, ...] = ()
    dialogs: tuple[ObservedDialog, ...] = ()
    application_states: tuple[ObservedApplicationState, ...] = ()
    headings: tuple[str, ...] = ()
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


class NavigationResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str
    title: str


class InteractionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action: str
    url: str
    resolution: LocatorResolutionEvidence


class ReadResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str
    url: str
    resolution: LocatorResolutionEvidence


class WaitResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    visible: bool = True
    url: str
    resolution: LocatorResolutionEvidence


class ScreenshotResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    url: str
