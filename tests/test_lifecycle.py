import ast
from pathlib import Path

import pytest

from capability.serialization import load_capability_artifact
from lifecycle.errors import ApprovalBlocked, IllegalLifecycleTransition
from lifecycle.evidence import write_lifecycle_evidence
from lifecycle.models import (
    CapabilityApprovalEvidence,
    LifecycleStatus,
    StabilityEvidence,
    ValidationCase,
    ValidationRun,
    ValidationRunStatus,
    ValidationSummary,
)
from lifecycle.registry import CapabilityCatalog
from lifecycle.service import CapabilityLifecycleService
from lifecycle.stability import calculate_stability, run_validation_cases
from replay.results import ReplayResult, ReplayStatus


PROJECT_ROOT = Path(__file__).resolve().parent.parent
CAPABILITY_PATH = (
    PROJECT_ROOT
    / "capabilities"
    / "legacycore.member.lookup_savings_balance.v1.json"
)
ARTIFACT_SHA256 = (
    "64a7c76eddef34948ede70b5f12d5ebf15b8c7a8ed308b2434aee1bd63a6e09f"
)


def validation_summary(*, passed: bool = True) -> ValidationSummary:
    return ValidationSummary(
        schema_valid=True,
        artifact_integrity_valid=True,
        tenant_bindings_valid=passed,
        replay_cases_total=5,
        replay_cases_passed=5 if passed else 4,
        critical_policy_issues=0,
        passed=passed,
        failures=() if passed else ("tenant binding validation failed",),
    )


def stable_summary():
    return calculate_stability(
        tuple(
            ValidationRun(
                run_number=index,
                case_id=f"case-{index}",
                tenant="riverbank" if index <= 3 else "metro",
                status=ValidationRunStatus.SUCCESS,
                outputs={"savings_balance": "$1.00"},
                expected_output_matched=True,
            )
            for index in range(1, 6)
        )
    )


def draft_record():
    artifact = load_capability_artifact(CAPABILITY_PATH)
    return CapabilityLifecycleService().create_draft(
        artifact,
        artifact_sha256=ARTIFACT_SHA256,
        tenants=("riverbank", "metro"),
    )


def test_valid_draft_to_validated_transition_records_reason() -> None:
    validated = CapabilityLifecycleService().validate(
        draft_record(),
        validation=validation_summary(),
        stability=stable_summary(),
    )

    assert validated.status == LifecycleStatus.VALIDATED
    assert validated.validated_at is not None
    assert validated.transitions[-1].from_status == LifecycleStatus.DRAFT
    assert validated.transitions[-1].to_status == LifecycleStatus.VALIDATED


def test_valid_validated_to_approved_transition() -> None:
    service = CapabilityLifecycleService()
    validated = service.validate(
        draft_record(),
        validation=validation_summary(),
        stability=stable_summary(),
    )
    approved = service.approve(validated)

    assert approved.status == LifecycleStatus.APPROVED
    assert approved.approved_at is not None
    assert [item.to_status for item in approved.transitions] == [
        LifecycleStatus.VALIDATED,
        LifecycleStatus.APPROVED,
    ]


def test_illegal_lifecycle_transition_is_rejected() -> None:
    with pytest.raises(IllegalLifecycleTransition, match="cannot approve"):
        CapabilityLifecycleService().approve(draft_record())


def test_failed_tenant_validation_prevents_validated_status() -> None:
    with pytest.raises(ApprovalBlocked, match="validation did not pass"):
        CapabilityLifecycleService().validate(
            draft_record(),
            validation=validation_summary(passed=False),
            stability=stable_summary(),
        )


def test_hard_replay_failure_prevents_approval() -> None:
    unstable = calculate_stability(
        (
            ValidationRun(
                run_number=1,
                case_id="hard-failure",
                tenant="metro",
                status=ValidationRunStatus.HARD_FAILURE,
                expected_output_matched=False,
                failure_type="TargetNotFoundError",
            ),
        )
    )
    service = CapabilityLifecycleService()
    validated = service.validate(
        draft_record(),
        validation=validation_summary(),
        stability=unstable,
    )

    with pytest.raises(ApprovalBlocked, match="stability threshold"):
        service.approve(validated)


def test_stability_summary_calculation_is_bounded_and_exact() -> None:
    summary = stable_summary()

    assert summary.total_runs == 5
    assert summary.successful_executions == 5
    assert summary.hard_failures == 0
    assert summary.escalations == 0
    assert summary.success_rate == 1.0
    assert summary.approved_for_unattended_replay is True
    assert summary.interpretation == "lightweight_validation_signal"


def test_expected_business_outcome_is_not_an_executor_failure() -> None:
    summary = calculate_stability(
        (
            ValidationRun(
                run_number=1,
                case_id="member-not-found",
                tenant="metro",
                status=ValidationRunStatus.BUSINESS_OUTCOME,
                expected_output_matched=True,
            ),
        )
    )

    assert summary.business_outcomes == 1
    assert summary.hard_failures == 0
    assert summary.qualified_completion_rate == 1.0
    assert summary.approved_for_unattended_replay is True


def replay_success(case: ValidationCase, run_number: int) -> ReplayResult:
    return ReplayResult(
        status=ReplayStatus.SUCCESS,
        run_id=f"run-00000000-0000-0000-0000-{run_number:012d}",
        capability_id="legacycore.member.lookup_savings_balance",
        capability_version="1.0.0",
        tenant=case.tenant,
        base_capability_id="legacycore.member.lookup_savings_balance",
        base_capability_version="1.0.0",
        binding_version="1.0.0",
        parameters={"member_id": case.member_id},
        outputs=case.expected_output,
        steps_executed=4,
        evidence_path=f"case-{run_number}.jsonl",
    )


@pytest.mark.asyncio
async def test_validation_runner_executes_declared_count_and_order_once() -> None:
    cases = tuple(
        ValidationCase(
            case_id=f"case-{index}",
            tenant="metro",
            member_id=str(10000 + index),
            expected_output={"savings_balance": f"${index}.00"},
        )
        for index in range(1, 4)
    )
    called: list[str] = []

    async def execute(case: ValidationCase) -> ReplayResult:
        called.append(case.case_id)
        return replay_success(case, len(called))

    runs = await run_validation_cases(cases, execute)

    assert called == ["case-1", "case-2", "case-3"]
    assert [item.run_number for item in runs] == [1, 2, 3]
    assert all(item.llm_calls == 0 for item in runs)


def test_lifecycle_evidence_and_local_catalog_are_generated(tmp_path: Path) -> None:
    service = CapabilityLifecycleService()
    validated = service.validate(
        draft_record(),
        validation=validation_summary(),
        stability=stable_summary(),
    )
    approved = service.approve(validated)
    evidence = CapabilityApprovalEvidence(
        capability_id=approved.capability_id,
        artifact_version=approved.artifact_version,
        initial_status=LifecycleStatus.DRAFT,
        final_status=approved.status,
        validation_summary=approved.validation_summary,
        stability_summary=approved.stability_summary,
        transitions=approved.transitions,
    )
    evidence_path = write_lifecycle_evidence(tmp_path / "approval.json", evidence)
    catalog = CapabilityCatalog(tmp_path / "catalog")
    catalog_path = catalog.save(approved)

    assert evidence_path.is_file()
    assert '"final_status": "approved"' in evidence_path.read_text()
    assert catalog_path.is_file()
    assert catalog.load(approved.capability_id, approved.artifact_version) == approved


def test_lifecycle_metadata_does_not_rewrite_draft_artifact() -> None:
    before = CAPABILITY_PATH.read_bytes()
    artifact = load_capability_artifact(CAPABILITY_PATH)
    approved = CapabilityLifecycleService().approve(
        CapabilityLifecycleService().validate(
            draft_record(),
            validation=validation_summary(),
            stability=stable_summary(),
        )
    )

    assert approved.status == LifecycleStatus.APPROVED
    assert artifact.status.value == "draft"
    assert CAPABILITY_PATH.read_bytes() == before


def test_stability_evidence_has_zero_llm_calls() -> None:
    runs = tuple(
        ValidationRun(
            run_number=index,
            case_id=f"case-{index}",
            tenant="metro",
            status=ValidationRunStatus.SUCCESS,
            expected_output_matched=True,
        )
        for index in range(1, 4)
    )
    evidence = StabilityEvidence(
        capability_id="legacycore.member.lookup_savings_balance",
        artifact_version="1.0.0",
        runs=runs,
        summary=calculate_stability(runs),
    )

    assert evidence.llm_calls == 0
    assert all(run.llm_calls == 0 for run in evidence.runs)


def test_lifecycle_package_has_no_model_provider_dependency() -> None:
    imports: set[str] = set()
    source = ""
    for path in (PROJECT_ROOT / "lifecycle").glob("*.py"):
        text = path.read_text()
        source += text
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)

    assert "openai" not in imports
    assert "discovery.llm" not in imports
    assert "OPENAI_API_KEY" not in source
