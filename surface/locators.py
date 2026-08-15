"""Small helpers for deterministic locator ordering."""

from typing import TypeAlias

from surface.models import LocatorBundle, TargetLocator


SurfaceTarget: TypeAlias = TargetLocator | LocatorBundle


def ordered_locators(target: SurfaceTarget) -> tuple[TargetLocator, ...]:
    if isinstance(target, LocatorBundle):
        return target.ordered()
    return (target,)
