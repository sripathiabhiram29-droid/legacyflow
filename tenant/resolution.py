"""Pure deterministic application of tenant-specific deltas."""

from capability.schema import CapabilityArtifact
from tenant.errors import TenantVariantMismatch
from tenant.models import (
    TenantBinding,
    TenantOverrideApplied,
    TenantResolution,
)
from tenant.validation import validate_binding_identity


def _mismatch(
    base: CapabilityArtifact,
    binding: TenantBinding,
    *,
    component: str,
    expected: str,
    observed: str,
) -> TenantVariantMismatch:
    return TenantVariantMismatch(
        tenant=binding.tenant_id,
        capability_id=base.id,
        binding_version=binding.binding_version,
        component=component,
        expected=expected,
        observed=observed,
        message=(
            f"tenant override mismatch at {component}: expected base value "
            f"{expected!r}, observed {observed!r}"
        ),
    )


def resolve_tenant_capability(
    base: CapabilityArtifact,
    binding: TenantBinding,
    *,
    target_url: str | None = None,
) -> TenantResolution:
    """Return a new resolved artifact; never mutate or write the base artifact."""

    validate_binding_identity(base, binding, target_url=target_url)
    data = base.model_dump(mode="json")
    events: list[TenantOverrideApplied] = []
    steps = {step["id"]: step for step in data["steps"]}

    for override in binding.locator_overrides:
        step = steps.get(override.step_id)
        if step is None or "target" not in step:
            raise _mismatch(
                base,
                binding,
                component=f"step:{override.step_id}",
                expected=override.expected_base_value,
                observed="missing step or target",
            )
        observed = step["target"]["primary"]["value"]
        if observed != override.expected_base_value:
            raise _mismatch(
                base,
                binding,
                component=f"step:{override.step_id}.target.primary.value",
                expected=override.expected_base_value,
                observed=observed,
            )
        step["target"]["primary"]["value"] = override.resolved_value
        events.append(
            TenantOverrideApplied(
                tenant=binding.tenant_id,
                component="step",
                step_id=override.step_id,
                field="target.primary.value",
                base_value=observed,
                resolved_value=override.resolved_value,
            )
        )
        for index, fallback in enumerate(step["target"]["fallbacks"]):
            if fallback["value"] != override.expected_base_value:
                continue
            fallback["value"] = override.resolved_value
            events.append(
                TenantOverrideApplied(
                    tenant=binding.tenant_id,
                    component="step",
                    step_id=override.step_id,
                    field=f"target.fallbacks[{index}].value",
                    base_value=override.expected_base_value,
                    resolved_value=override.resolved_value,
                )
            )

    extractions = {
        extraction["output"]: extraction for extraction in data["output_extractions"]
    }
    for override in binding.extraction_overrides:
        extraction = extractions.get(override.output)
        if extraction is None or override.field not in extraction:
            raise _mismatch(
                base,
                binding,
                component=f"output:{override.output}.{override.field}",
                expected=override.expected_base_value,
                observed="missing output extraction field",
            )
        observed = extraction[override.field]
        if observed != override.expected_base_value:
            raise _mismatch(
                base,
                binding,
                component=f"output:{override.output}.{override.field}",
                expected=override.expected_base_value,
                observed=observed,
            )
        extraction[override.field] = override.resolved_value
        events.append(
            TenantOverrideApplied(
                tenant=binding.tenant_id,
                component="output_extraction",
                output=override.output,
                field=override.field,
                base_value=observed,
                resolved_value=override.resolved_value,
            )
        )

    data["application"]["tenant"] = binding.tenant_id
    return TenantResolution(
        binding=binding,
        resolved_capability=CapabilityArtifact.model_validate(data),
        events=tuple(events),
    )
