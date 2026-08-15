"""Portable computer-surface contract and concrete adapters."""

from surface.base import Surface
from surface.errors import (
    SurfaceError,
    SurfaceInteractionError,
    SurfaceNavigationError,
    SurfaceTimeoutError,
    TargetNotEnabledError,
    TargetNotFoundError,
    TargetNotVisibleError,
)
from surface.locators import SurfaceTarget
from surface.models import (
    InteractionResult,
    LocatorBundle,
    LocatorResolutionEvidence,
    LocatorStrategy,
    NavigationResult,
    ObservedControl,
    ObservedDialog,
    ObservedApplicationState,
    ReadResult,
    ScreenshotResult,
    SurfaceObservation,
    TargetLocator,
    WaitResult,
)

__all__ = [
    "InteractionResult",
    "LocatorBundle",
    "LocatorResolutionEvidence",
    "LocatorStrategy",
    "NavigationResult",
    "ObservedControl",
    "ObservedDialog",
    "ObservedApplicationState",
    "ReadResult",
    "ScreenshotResult",
    "Surface",
    "SurfaceError",
    "SurfaceInteractionError",
    "SurfaceNavigationError",
    "SurfaceObservation",
    "SurfaceTarget",
    "SurfaceTimeoutError",
    "TargetLocator",
    "TargetNotEnabledError",
    "TargetNotFoundError",
    "TargetNotVisibleError",
    "WaitResult",
]
