"""Validate replay cases, calculate stability, and approve a capability."""

import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from capability.serialization import load_capability_artifact
from lifecycle.evidence import write_lifecycle_evidence
from lifecycle.models import (
    CapabilityApprovalEvidence,
    StabilityEvidence,
    ValidationCase,
    ValidationRunStatus,
    ValidationSummary,
)
from lifecycle.registry import CapabilityCatalog
from lifecycle.service import CapabilityLifecycleService
from lifecycle.stability import calculate_stability, run_validation_cases
from replay.executor import ReplayExecutor
from replay.models import ReplayExecutorConfig, ReplayInvocation
from surface.playwright_surface import PlaywrightSurfaceConfig, PlaywrightWebSurface
from tenant.registry import TenantRegistry
from tenant.resolution import resolve_tenant_capability


DEFAULT_CAPABILITY = (
    PROJECT_ROOT
    / "capabilities"
    / "legacycore.member.lookup_savings_balance.v1.json"
)
EXPECTED_ARTIFACT_SHA256 = (
    "64a7c76eddef34948ede70b5f12d5ebf15b8c7a8ed308b2434aee1bd63a6e09f"
)
VALIDATION_CASES = (
    ValidationCase(
        case_id="riverbank-10001",
        tenant="riverbank",
        member_id="10001",
        expected_output={"savings_balance": "$5,231.42"},
    ),
    ValidationCase(
        case_id="riverbank-10002",
        tenant="riverbank",
        member_id="10002",
        expected_output={"savings_balance": "$8,421.10"},
    ),
    ValidationCase(
        case_id="riverbank-10003",
        tenant="riverbank",
        member_id="10003",
        expected_output={"savings_balance": "$12,505.63"},
    ),
    ValidationCase(
        case_id="metro-10002",
        tenant="metro",
        member_id="10002",
        expected_output={"savings_balance": "$8,421.10"},
    ),
    ValidationCase(
        case_id="metro-10003",
        tenant="metro",
        member_id="10003",
        expected_output={"savings_balance": "$12,505.63"},
    ),
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capability", default=str(DEFAULT_CAPABILITY))
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument(
        "--expected-sha256",
        default=EXPECTED_ARTIFACT_SHA256,
    )
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    source = Path(args.capability).expanduser().resolve()
    artifact_bytes_before = source.read_bytes()
    artifact_sha = sha256(artifact_bytes_before).hexdigest()
    artifact = load_capability_artifact(source)
    registry = TenantRegistry()
    raw_results = []

    binding_failures: list[str] = []
    for tenant in ("riverbank", "metro"):
        try:
            binding = registry.resolve(tenant, artifact.id)
            resolve_tenant_capability(
                artifact,
                binding,
                target_url=f"{args.base_url}/{tenant}/?scenario=normal",
            )
        except Exception as error:
            binding_failures.append(f"{tenant}: {type(error).__name__}")

    async def execute(case: ValidationCase):
        binding = registry.resolve(case.tenant, artifact.id)
        case_dir = PROJECT_ROOT / "evidence" / "stage10-validation-runs"
        runner = ReplayExecutor(
            surface=PlaywrightWebSurface(
                PlaywrightSurfaceConfig(
                    headless=not args.headed,
                    action_timeout_ms=1_500,
                    navigation_timeout_ms=6_000,
                )
            ),
            config=ReplayExecutorConfig(
                evidence_path=case_dir / f"{case.case_id}.jsonl",
                final_screenshot_path=case_dir / f"{case.case_id}.png",
                overall_timeout_seconds=20,
            ),
        )
        result = await runner.run(
            artifact,
            ReplayInvocation(
                capability_path=source,
                parameters={"member_id": case.member_id},
                target_url=(
                    f"{args.base_url}/{case.tenant}/?scenario=normal"
                ),
            ),
            binding,
        )
        raw_results.append(result)
        return result

    runs = await run_validation_cases(VALIDATION_CASES, execute)
    stability = calculate_stability(runs)
    replay_passes = sum(
        item.status
        in {ValidationRunStatus.SUCCESS, ValidationRunStatus.BUSINESS_OUTCOME}
        and item.expected_output_matched
        for item in runs
    )
    critical_policy_issues = sum(
        result.failure is not None
        and result.failure.failure_type == "PolicyBlockedError"
        for result in raw_results
    )
    failures: list[str] = []
    if artifact_sha != args.expected_sha256:
        failures.append("artifact SHA-256 did not match expected integrity value")
    failures.extend(binding_failures)
    if replay_passes != len(VALIDATION_CASES):
        failures.append("one or more deterministic replay cases failed")
    validation = ValidationSummary(
        schema_valid=True,
        artifact_integrity_valid=artifact_sha == args.expected_sha256,
        tenant_bindings_valid=not binding_failures,
        replay_cases_total=len(VALIDATION_CASES),
        replay_cases_passed=replay_passes,
        critical_policy_issues=critical_policy_issues,
        passed=not failures and critical_policy_issues == 0,
        failures=tuple(failures),
    )

    service = CapabilityLifecycleService()
    draft = service.create_draft(
        artifact,
        artifact_sha256=artifact_sha,
        tenants=registry.tenants_for(artifact.id),
    )
    validated = service.validate(
        draft,
        validation=validation,
        stability=stability,
    )
    approved = service.approve(validated)

    stability_path = write_lifecycle_evidence(
        PROJECT_ROOT / "evidence" / "stage10-stability.json",
        StabilityEvidence(
            capability_id=artifact.id,
            artifact_version=artifact.version,
            runs=runs,
            summary=stability,
        ),
    )
    approval_path = write_lifecycle_evidence(
        PROJECT_ROOT / "evidence" / "stage10-approval.json",
        CapabilityApprovalEvidence(
            capability_id=artifact.id,
            artifact_version=artifact.version,
            initial_status=draft.status,
            final_status=approved.status,
            validation_summary=validation,
            stability_summary=stability,
            transitions=approved.transitions,
        ),
    )
    catalog_path = CapabilityCatalog(
        PROJECT_ROOT / "capability_registry"
    ).save(approved)
    if source.read_bytes() != artifact_bytes_before:
        raise RuntimeError("validation modified the immutable capability artifact")

    print(
        json.dumps(
            {
                "capability_id": approved.capability_id,
                "artifact_version": approved.artifact_version,
                "status": approved.status,
                "tenants": approved.tenants,
                "stability": stability.model_dump(mode="json"),
                "validation": validation.model_dump(mode="json"),
                "llm_calls": 0,
                "evidence": {
                    "stability": str(stability_path),
                    "approval": str(approval_path),
                    "catalog": str(catalog_path),
                },
            },
            indent=2,
            default=str,
        )
    )
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
