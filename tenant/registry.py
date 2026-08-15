"""Small deterministic local tenant-binding registry."""

from tenant.bindings import load_builtin_bindings
from tenant.errors import TenantBindingNotFound
from tenant.models import TenantBinding


class TenantRegistry:
    def __init__(self, bindings: tuple[TenantBinding, ...] | None = None) -> None:
        values = bindings if bindings is not None else load_builtin_bindings()
        self._bindings = {
            (item.tenant_id, item.base_capability_id): item for item in values
        }
        if len(self._bindings) != len(values):
            raise ValueError("duplicate tenant/capability binding")

    def resolve(self, tenant_id: str, capability_id: str) -> TenantBinding:
        key = (tenant_id.lower(), capability_id)
        binding = self._bindings.get(key)
        if binding is None:
            raise TenantBindingNotFound(
                f"no binding for tenant {tenant_id!r} and capability {capability_id!r}"
            )
        return binding

    def tenants_for(self, capability_id: str) -> tuple[str, ...]:
        return tuple(
            sorted(
                tenant
                for tenant, registered_capability in self._bindings
                if registered_capability == capability_id
            )
        )
