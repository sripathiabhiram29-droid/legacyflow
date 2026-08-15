"""Typed tenant binding and resolution models."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from capability.schema import CapabilityArtifact


class LocatorValueOverride(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    step_id: str = Field(min_length=1, max_length=150)
    expected_base_value: str = Field(min_length=1, max_length=500)
    resolved_value: str = Field(min_length=1, max_length=500)


class ExtractionFieldOverride(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    output: str = Field(min_length=1, max_length=100)
    field: Literal["row_column", "row_value", "value_column"]
    expected_base_value: str = Field(min_length=1, max_length=500)
    resolved_value: str = Field(min_length=1, max_length=500)


class TenantBinding(BaseModel):
    """Only the tenant-specific delta from one immutable base capability."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant_id: str = Field(pattern=r"^[a-z][a-z0-9_-]*$", max_length=100)
    vendor: str = Field(min_length=1, max_length=200)
    product: str = Field(min_length=1, max_length=200)
    version_hint: str = Field(min_length=1, max_length=100)
    base_capability_id: str = Field(min_length=1, max_length=200)
    base_capability_version: str = Field(min_length=1, max_length=100)
    binding_version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    start_route_prefix: str = Field(pattern=r"^/[a-z][a-z0-9_-]*/$")
    locator_overrides: tuple[LocatorValueOverride, ...] = ()
    extraction_overrides: tuple[ExtractionFieldOverride, ...] = ()
    last_validated_at: datetime | None = None

    @model_validator(mode="after")
    def unique_overrides(self) -> "TenantBinding":
        step_ids = [item.step_id for item in self.locator_overrides]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("locator overrides must have unique step IDs")
        extraction_keys = [
            (item.output, item.field) for item in self.extraction_overrides
        ]
        if len(extraction_keys) != len(set(extraction_keys)):
            raise ValueError("extraction overrides must have unique output fields")
        return self


class TenantOverrideApplied(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["tenant_override_applied"] = "tenant_override_applied"
    tenant: str
    component: Literal["step", "output_extraction"]
    step_id: str | None = None
    output: str | None = None
    field: str
    base_value: str
    resolved_value: str


class TenantBindingResolved(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["tenant_binding_resolved"] = "tenant_binding_resolved"
    tenant: str
    base_capability_id: str
    base_capability_version: str
    binding_version: str
    rediscovery: Literal[False] = False
    override_count: int = Field(ge=0)


class TenantVariantMismatchEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["tenant_variant_mismatch"] = "tenant_variant_mismatch"
    tenant: str
    capability_id: str
    binding_version: str
    component: str
    expected: str
    observed: str


class TenantResolution(BaseModel):
    """Immutable, auditable result of applying one binding."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    binding: TenantBinding
    resolved_capability: CapabilityArtifact
    events: tuple[TenantOverrideApplied, ...] = ()
    rediscovery: Literal[False] = False
