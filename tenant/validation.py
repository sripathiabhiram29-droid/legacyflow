"""Deterministic checks for binding/base compatibility."""

from urllib.parse import urlparse

from capability.schema import CapabilityArtifact
from tenant.errors import TenantVariantMismatch
from tenant.models import TenantBinding


def validate_binding_identity(
    base: CapabilityArtifact,
    binding: TenantBinding,
    *,
    target_url: str | None = None,
) -> None:
    checks = (
        ("capability.id", binding.base_capability_id, base.id),
        ("capability.version", binding.base_capability_version, base.version),
        ("application.vendor", binding.vendor, base.application.vendor),
        ("application.product", binding.product, base.application.product),
        ("application.version_hint", binding.version_hint, base.application.version_hint),
    )
    for component, expected, observed in checks:
        if expected != observed:
            raise TenantVariantMismatch(
                tenant=binding.tenant_id,
                capability_id=base.id,
                binding_version=binding.binding_version,
                component=component,
                expected=str(expected),
                observed=str(observed),
                message=(
                    f"tenant binding {component} expected {expected!r}, "
                    f"but the base artifact contains {observed!r}"
                ),
            )

    if target_url is not None:
        route = urlparse(target_url).path or "/"
        if not route.startswith(binding.start_route_prefix):
            raise TenantVariantMismatch(
                tenant=binding.tenant_id,
                capability_id=base.id,
                binding_version=binding.binding_version,
                component="start_route",
                expected=binding.start_route_prefix,
                observed=route,
                message=(
                    f"tenant {binding.tenant_id!r} requires a start route under "
                    f"{binding.start_route_prefix!r}; observed {route!r}"
                ),
            )
