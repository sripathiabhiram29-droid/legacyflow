"""Deterministic multi-case stability calculation."""

from collections.abc import Awaitable, Callable

from replay.results import ReplayResult, ReplayStatus
from lifecycle.models import (
    StabilitySummary,
    ValidationCase,
    ValidationRun,
    ValidationRunStatus,
)


ReplayCaseRunner = Callable[[ValidationCase], Awaitable[ReplayResult]]


def replay_to_validation_run(
    result: ReplayResult,
    case: ValidationCase,
    *,
    run_number: int,
) -> ValidationRun:
    if result.status == ReplayStatus.SUCCESS:
        status = ValidationRunStatus.SUCCESS
    elif result.status == ReplayStatus.BUSINESS_OUTCOME:
        status = ValidationRunStatus.BUSINESS_OUTCOME
    elif result.status == ReplayStatus.ESCALATION_REQUIRED:
        status = ValidationRunStatus.ESCALATION
    else:
        status = ValidationRunStatus.HARD_FAILURE
    return ValidationRun(
        run_number=run_number,
        case_id=case.case_id,
        tenant=case.tenant,
        status=status,
        outputs=result.outputs,
        expected_output_matched=(
            status == ValidationRunStatus.BUSINESS_OUTCOME
            or result.outputs == case.expected_output
        ),
        recovery_events=len(result.recoveries),
        run_id=result.run_id,
        failure_type=(result.failure.failure_type if result.failure else None),
    )


def calculate_stability(runs: tuple[ValidationRun, ...]) -> StabilitySummary:
    total = len(runs)
    successes = sum(item.status == ValidationRunStatus.SUCCESS for item in runs)
    business = sum(
        item.status == ValidationRunStatus.BUSINESS_OUTCOME for item in runs
    )
    failures = sum(item.status == ValidationRunStatus.HARD_FAILURE for item in runs)
    escalations = sum(item.status == ValidationRunStatus.ESCALATION for item in runs)
    recoveries = sum(item.recovery_events for item in runs)
    mismatches = sum(not item.expected_output_matched for item in runs)
    success_rate = successes / total if total else 0.0
    qualified_rate = (successes + business) / total if total else 0.0
    approved = (
        total > 0
        and failures == 0
        and escalations == 0
        and mismatches == 0
        and qualified_rate == 1.0
        and all(item.llm_calls == 0 for item in runs)
    )
    return StabilitySummary(
        total_runs=total,
        successful_executions=successes,
        business_outcomes=business,
        hard_failures=failures,
        escalations=escalations,
        recovery_events=recoveries,
        output_mismatches=mismatches,
        success_rate=success_rate,
        qualified_completion_rate=qualified_rate,
        approved_for_unattended_replay=approved,
    )


async def run_validation_cases(
    cases: tuple[ValidationCase, ...],
    execute: ReplayCaseRunner,
) -> tuple[ValidationRun, ...]:
    """Run each configured case exactly once, in declared order."""

    results: list[ValidationRun] = []
    for run_number, case in enumerate(cases, start=1):
        replay = await execute(case)
        results.append(
            replay_to_validation_run(replay, case, run_number=run_number)
        )
    return tuple(results)
