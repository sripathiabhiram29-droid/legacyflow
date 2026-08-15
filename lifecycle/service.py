"""Deterministic draft → validated → approved transitions."""

from datetime import datetime, timezone

from capability.schema import CapabilityArtifact
from lifecycle.errors import ApprovalBlocked, IllegalLifecycleTransition
from lifecycle.models import (
    CapabilityStatusRecord,
    LifecycleStatus,
    LifecycleTransition,
    StabilitySummary,
    ValidationSummary,
)


class CapabilityLifecycleService:
    def create_draft(
        self,
        artifact: CapabilityArtifact,
        *,
        artifact_sha256: str,
        tenants: tuple[str, ...],
    ) -> CapabilityStatusRecord:
        return CapabilityStatusRecord(
            capability_id=artifact.id,
            artifact_version=artifact.version,
            artifact_sha256=artifact_sha256,
            name=artifact.name,
            status=LifecycleStatus.DRAFT,
            created_at=artifact.provenance.created_at,
            tenants=tuple(sorted(tenants)),
        )

    def validate(
        self,
        record: CapabilityStatusRecord,
        *,
        validation: ValidationSummary,
        stability: StabilitySummary,
    ) -> CapabilityStatusRecord:
        if record.status != LifecycleStatus.DRAFT:
            raise IllegalLifecycleTransition(
                f"cannot validate capability from status {record.status}"
            )
        if not validation.passed:
            raise ApprovalBlocked(("deterministic validation did not pass",))
        now = datetime.now(timezone.utc)
        transition = LifecycleTransition(
            from_status=record.status,
            to_status=LifecycleStatus.VALIDATED,
            reason="Schema, integrity, tenant bindings, and replay cases passed.",
            timestamp=now,
        )
        return record.model_copy(
            update={
                "status": LifecycleStatus.VALIDATED,
                "validated_at": now,
                "validation_summary": validation,
                "stability_summary": stability,
                "transitions": (*record.transitions, transition),
            }
        )

    def approve(self, record: CapabilityStatusRecord) -> CapabilityStatusRecord:
        if record.status != LifecycleStatus.VALIDATED:
            raise IllegalLifecycleTransition(
                f"cannot approve capability from status {record.status}"
            )
        reasons: list[str] = []
        if record.validation_summary is None or not record.validation_summary.passed:
            reasons.append("successful deterministic validation is required")
        if (
            record.stability_summary is None
            or not record.stability_summary.approved_for_unattended_replay
        ):
            reasons.append("lightweight replay stability threshold did not pass")
        if (
            record.validation_summary is not None
            and record.validation_summary.critical_policy_issues > 0
        ):
            reasons.append("unresolved critical policy issues exist")
        if reasons:
            raise ApprovalBlocked(tuple(reasons))

        now = datetime.now(timezone.utc)
        transition = LifecycleTransition(
            from_status=record.status,
            to_status=LifecycleStatus.APPROVED,
            reason="Deterministic validation and stability requirements passed.",
            timestamp=now,
        )
        return record.model_copy(
            update={
                "status": LifecycleStatus.APPROVED,
                "approved_at": now,
                "transitions": (*record.transitions, transition),
            }
        )
