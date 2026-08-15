"""Structured errors for deterministic tenant binding resolution."""

from dataclasses import dataclass


class TenantError(RuntimeError):
    """Base tenant-binding error."""


class TenantBindingNotFound(TenantError):
    """No local binding exists for a tenant/capability pair."""


@dataclass(frozen=True)
class TenantVariantMismatch(TenantError):
    """A binding does not match the immutable base artifact."""

    tenant: str
    capability_id: str
    binding_version: str
    component: str
    expected: str
    observed: str
    message: str

    def __str__(self) -> str:
        return self.message
