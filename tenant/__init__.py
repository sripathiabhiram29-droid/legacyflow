"""Typed cross-tenant capability binding and resolution."""

from tenant.models import TenantBinding, TenantResolution
from tenant.registry import TenantRegistry
from tenant.resolution import resolve_tenant_capability

__all__ = [
    "TenantBinding",
    "TenantRegistry",
    "TenantResolution",
    "resolve_tenant_capability",
]
