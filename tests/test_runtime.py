import ast
from collections.abc import Iterator
import json
import os
from pathlib import Path
import socket
from threading import Thread
from time import monotonic, sleep

import pytest
import uvicorn

from app.main import app
from capability.schema import CapabilityArtifact
from capability.serialization import load_capability_artifact
from replay.executor import ReplayExecutor
from replay.models import ReplayExecutorConfig, ReplayInvocation
from replay.results import ReplayStatus
from runtime.detector import RuntimeStateDetector
from runtime.models import (
    RecoveryResult,
    RuntimeClassification,
    RuntimeStateCode,
)
from runtime.outcomes import BusinessOutcome, BusinessOutcomeCode
from runtime.recovery import DeterministicRecoveryPolicy
from surface.errors import TargetNotFoundError
from surface.models import (
    LocatorBundle,
    LocatorResolutionEvidence,
    LocatorStrategy,
    ObservedApplicationState,
    ObservedDialog,
    SurfaceObservation,
    TargetLocator,
    WaitResult,
)
from surface.playwright_surface import PlaywrightSurfaceConfig, PlaywrightWebSurface


PROJECT_ROOT = Path(__file__).resolve().parent.parent
CAPABILITY_PATH = (
    PROJECT_ROOT
    / "capabilities"
    / "legacycore.member.lookup_savings_balance.v1.json"
)


@pytest.fixture
def capability() -> CapabilityArtifact:
    return load_capability_artifact(CAPABILITY_PATH)


def test_business_outcome_enum_and_model_are_typed() -> None:
    outcome = BusinessOutcome(
        code=BusinessOutcomeCode.MEMBER_NOT_FOUND,
        message="No member exists for the supplied identifier.",
    )

    assert outcome.code == BusinessOutcomeCode.MEMBER_NOT_FOUND
    assert BusinessOutcomeCode.PERMISSION_DENIED.value == "PERMISSION_DENIED"
    assert outcome.model_dump(mode="json")["code"] == "MEMBER_NOT_FOUND"


@pytest.mark.parametrize(
    ("application_code", "runtime_code", "classification"),
    [
        (
            "MEMBER-NOT-FOUND",
            RuntimeStateCode.MEMBER_NOT_FOUND,
            RuntimeClassification.BUSINESS_OUTCOME,
        ),
        (
            "ACCESS-403",
            RuntimeStateCode.PERMISSION_DENIED,
            RuntimeClassification.BUSINESS_OUTCOME,
        ),
        (
            "SESSION-EXPIRED",
            RuntimeStateCode.SESSION_EXPIRED,
            RuntimeClassification.ESCALATION_REQUIRED,
        ),
    ],
)
def test_detector_classifies_machine_readable_application_states(
    application_code: str,
    runtime_code: RuntimeStateCode,
    classification: RuntimeClassification,
) -> None:
    signal = RuntimeStateDetector().detect(
        SurfaceObservation(
            url="http://example.test/state",
            title="State",
            visible_text="bounded text is not used for detection",
            application_states=(
                ObservedApplicationState(code=application_code, role="alert"),
            ),
        )
    )

    assert signal is not None
    assert signal.code == runtime_code
    assert signal.classification == classification


def test_detector_escalates_unexpected_dialog_without_reading_raw_page() -> None:
    signal = RuntimeStateDetector().detect(
        SurfaceObservation(
            url="http://example.test/dialog",
            title="Dialog",
            visible_text="",
            dialogs=(
                ObservedDialog(
                    name="System Notice",
                    text="Dialog body deliberately remains outside the signal.",
                ),
            ),
        )
    )

    assert signal is not None
    assert signal.code == RuntimeStateCode.UNEXPECTED_DIALOG
    assert signal.classification == RuntimeClassification.ESCALATION_REQUIRED
    assert signal.observed == "dialog:System Notice"
    assert "Dialog body" not in signal.model_dump_json()


class RecoveryProbe:
    def __init__(self, target: LocatorBundle, *, recover_on_attempt: int | None):
        self.target = target
        self.recover_on_attempt = recover_on_attempt
        self.attempts = 0

    async def wait_for(self, target: LocatorBundle) -> WaitResult:
        assert target == self.target
        self.attempts += 1
        if self.recover_on_attempt != self.attempts:
            raise TargetNotFoundError(
                action="wait_for",
                target=target,
                current_url="http://example.test/slow",
                timeout_ms=250,
            )
        locator = target.primary
        return WaitResult(
            url="http://example.test/recovered",
            resolution=LocatorResolutionEvidence(
                selected_strategy=locator.strategy,
                selected_value=locator.value,
                selected_role=locator.role,
                fallback_index=0,
            ),
        )

    async def current_url(self) -> str:
        return "http://example.test/slow"


@pytest.mark.asyncio
async def test_slow_load_recovery_retry_is_finite_and_bounded() -> None:
    target = LocatorBundle(
        primary=TargetLocator(
            strategy=LocatorStrategy.CSS,
            value=".account-table",
        )
    )
    surface = RecoveryProbe(target, recover_on_attempt=None)
    recovery = await DeterministicRecoveryPolicy(max_attempts=2).recover_slow_load(
        surface=surface,  # type: ignore[arg-type]
        step_id="click-view-accounts",
        progress_target=target,
    )

    assert recovery.recovered is False
    assert surface.attempts == 2
    assert len(recovery.events) == 2
    assert all(event.result == RecoveryResult.EXHAUSTED for event in recovery.events)


@pytest.mark.asyncio
async def test_slow_load_recovery_stops_after_first_success() -> None:
    target = LocatorBundle(
        primary=TargetLocator(
            strategy=LocatorStrategy.CSS,
            value=".account-table",
        )
    )
    surface = RecoveryProbe(target, recover_on_attempt=1)
    recovery = await DeterministicRecoveryPolicy(max_attempts=2).recover_slow_load(
        surface=surface,  # type: ignore[arg-type]
        step_id="click-view-accounts",
        progress_target=target,
    )

    assert recovery.recovered is True
    assert surface.attempts == 1
    assert recovery.events[0].result == RecoveryResult.RECOVERED


@pytest.fixture(scope="session")
def runtime_server_url() -> Iterator[str]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="warning", lifespan="off", ws="none")
    )
    thread = Thread(
        target=server.run,
        kwargs={"sockets": [listener]},
        daemon=True,
    )
    thread.start()
    deadline = monotonic() + 5
    while not server.started and thread.is_alive() and monotonic() < deadline:
        sleep(0.01)
    if not server.started:
        server.should_exit = True
        thread.join(timeout=5)
        pytest.fail("Local runtime test server did not start")

    yield f"http://127.0.0.1:{port}"

    server.should_exit = True
    thread.join(timeout=5)
    listener.close()
    assert not thread.is_alive(), "Local runtime test server did not stop"


async def run_real_scenario(
    *,
    capability: CapabilityArtifact,
    base_url: str,
    tmp_path: Path,
    scenario: str,
    member_id: str,
    action_timeout_ms: int = 1_500,
    recovery_attempts: int = 1,
) -> tuple:
    surface = PlaywrightWebSurface(
        PlaywrightSurfaceConfig(
            headless=True,
            action_timeout_ms=action_timeout_ms,
            navigation_timeout_ms=6_000,
        )
    )
    runner = ReplayExecutor(
        surface=surface,
        config=ReplayExecutorConfig(
            evidence_path=tmp_path / f"{scenario}.jsonl",
            final_screenshot_path=tmp_path / f"{scenario}.png",
            overall_timeout_seconds=15,
            recovery_attempt_limit=recovery_attempts,
        ),
    )
    result = await runner.run(
        capability,
        ReplayInvocation(
            capability_path=CAPABILITY_PATH,
            parameters={"member_id": member_id},
            target_url=f"{base_url}/riverbank/?scenario={scenario}",
        ),
    )
    assert surface.is_started is False
    return result, runner


@pytest.mark.asyncio
async def test_normal_member_10002_remains_unchanged_without_openai_key(
    capability: CapabilityArtifact,
    runtime_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result, _ = await run_real_scenario(
        capability=capability,
        base_url=runtime_server_url,
        tmp_path=tmp_path,
        scenario="normal",
        member_id="10002",
    )

    assert result.status == ReplayStatus.SUCCESS
    assert result.outputs == {"savings_balance": "$8,421.10"}
    assert result.llm_calls == 0
    assert result.recoveries == ()


@pytest.mark.asyncio
async def test_member_not_found_is_business_outcome_and_stops_replay(
    capability: CapabilityArtifact,
    runtime_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result, runner = await run_real_scenario(
        capability=capability,
        base_url=runtime_server_url,
        tmp_path=tmp_path,
        scenario="member_not_found",
        member_id="99999",
    )
    evidence = [json.loads(line) for line in runner.evidence.path.read_text().splitlines()]

    assert result.status == ReplayStatus.BUSINESS_OUTCOME
    assert result.outcome is not None
    assert result.outcome.code == BusinessOutcomeCode.MEMBER_NOT_FOUND
    assert result.failure is None
    assert result.steps_executed == 3
    assert any(record["event"] == "runtime_state" for record in evidence)
    assert not any(record.get("step_id") == "click-view-accounts" for record in evidence)


@pytest.mark.asyncio
async def test_permission_denied_is_business_outcome_not_surface_failure(
    capability: CapabilityArtifact,
    runtime_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result, _ = await run_real_scenario(
        capability=capability,
        base_url=runtime_server_url,
        tmp_path=tmp_path,
        scenario="permission_denied",
        member_id="10001",
    )

    assert result.status == ReplayStatus.BUSINESS_OUTCOME
    assert result.outcome is not None
    assert result.outcome.code == BusinessOutcomeCode.PERMISSION_DENIED
    assert result.failure is None
    assert result.outputs == {}


@pytest.mark.asyncio
async def test_slow_load_recovers_once_and_succeeds(
    capability: CapabilityArtifact,
    runtime_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result, runner = await run_real_scenario(
        capability=capability,
        base_url=runtime_server_url,
        tmp_path=tmp_path,
        scenario="slow_load",
        member_id="10001",
    )
    evidence = [json.loads(line) for line in runner.evidence.path.read_text().splitlines()]

    assert result.status == ReplayStatus.SUCCESS
    assert result.outputs == {"savings_balance": "$5,231.42"}
    assert len(result.recoveries) == 1
    assert result.recoveries[0].result == RecoveryResult.RECOVERED
    assert [record["event"] for record in evidence].count("recovery") == 1


@pytest.mark.asyncio
async def test_slow_load_recovery_exhaustion_becomes_hard_failure(
    capability: CapabilityArtifact,
    runtime_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    data = capability.model_dump(mode="json")
    data["output_extractions"][0]["target"] = {
        "primary": {
            "strategy": "css",
            "value": "#missing-recovery-progress-target",
            "role": None,
            "exact": True,
        },
        "fallbacks": [],
    }
    exhausted_capability = CapabilityArtifact.model_validate(data)
    result, _ = await run_real_scenario(
        capability=exhausted_capability,
        base_url=runtime_server_url,
        tmp_path=tmp_path,
        scenario="slow_load",
        member_id="10001",
        action_timeout_ms=500,
        recovery_attempts=1,
    )

    assert result.status == ReplayStatus.FAILURE
    assert result.failure is not None
    assert result.failure.recovery_attempts == 1
    assert result.failure.observed == "bounded slow-load recovery was exhausted"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scenario", "reason"),
    [
        ("unexpected_dialog", "unexpected_dialog"),
        ("session_expired", "session_expired"),
    ],
)
async def test_escalation_conditions_are_typed_and_capture_evidence(
    capability: CapabilityArtifact,
    runtime_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    reason: str,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result, runner = await run_real_scenario(
        capability=capability,
        base_url=runtime_server_url,
        tmp_path=tmp_path,
        scenario=scenario,
        member_id="10001",
    )
    evidence = [json.loads(line) for line in runner.evidence.path.read_text().splitlines()]

    assert result.status == ReplayStatus.ESCALATION_REQUIRED
    assert result.escalation is not None
    assert result.escalation.reason.value == reason
    assert result.llm_calls == 0
    assert Path(result.screenshot_path or "").stat().st_size > 0
    assert any(record["event"] == "runtime_state" for record in evidence)
    assert evidence[-1]["status"] == "escalation_required"


@pytest.mark.asyncio
async def test_broken_locator_is_hard_failure_with_debug_evidence(
    capability: CapabilityArtifact,
    runtime_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    data = capability.model_dump(mode="json")
    data["steps"][0]["target"] = {
        "primary": {
            "strategy": "role",
            "value": "Missing Primary Control",
            "role": "button",
            "exact": True,
        },
        "fallbacks": [
            {
                "strategy": "css",
                "value": "#missing-fallback-control",
                "role": None,
                "exact": True,
            }
        ],
    }
    broken = CapabilityArtifact.model_validate(data)
    result, runner = await run_real_scenario(
        capability=broken,
        base_url=runtime_server_url,
        tmp_path=tmp_path,
        scenario="normal",
        member_id="10001",
        action_timeout_ms=500,
    )

    assert result.status == ReplayStatus.FAILURE
    assert result.failure is not None
    assert result.failure.failure_type == "TargetNotFoundError"
    assert result.failure.step_id == "click-member-search"
    assert len(result.failure.locator_attempts) == 2
    assert result.failure.current_url is not None
    assert Path(result.screenshot_path or "").stat().st_size > 0
    assert str(runner.evidence.path) in result.failure.evidence_references


def test_runtime_and_replay_have_no_model_provider_dependencies() -> None:
    imported_modules: set[str] = set()
    source = ""
    for directory in (PROJECT_ROOT / "runtime", PROJECT_ROOT / "replay"):
        for path in sorted(directory.glob("*.py")):
            file_source = path.read_text(encoding="utf-8")
            source += file_source
            tree = ast.parse(file_source)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported_modules.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported_modules.add(node.module)

    assert "openai" not in imported_modules
    assert "discovery.llm" not in imported_modules
    assert "OPENAI_API_KEY" not in source
    assert "LLMClient" not in source


@pytest.mark.asyncio
async def test_stage6_replay_keeps_capability_artifact_immutable(
    capability: CapabilityArtifact,
    runtime_server_url: str,
    tmp_path: Path,
) -> None:
    before = CAPABILITY_PATH.read_bytes()
    await run_real_scenario(
        capability=capability,
        base_url=runtime_server_url,
        tmp_path=tmp_path,
        scenario="member_not_found",
        member_id="99999",
    )

    assert CAPABILITY_PATH.read_bytes() == before
