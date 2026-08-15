import json
from collections.abc import Iterator
from pathlib import Path
import socket
from threading import Thread
from time import monotonic, sleep

import pytest
from pydantic import BaseModel
import uvicorn

from app.main import app
from capability.schema import CapabilityArtifact
from capability.serialization import load_capability_artifact
from escalation.controller import HandoffController
from escalation.errors import AutomationControlError, IllegalControlTransitionError
from escalation.models import (
    ControlState,
    HandoffOutcomeCode,
    HandoffValidation,
    InterventionRequest,
    InterventionRisk,
    OperatorDecision,
)
from escalation.operator import ScriptedOperator
from escalation.session import HandoffSession, HumanOwnedSurface
from replay.executor import ReplayExecutor
from replay.models import ReplayExecutorConfig, ReplayInvocation
from replay.results import ReplayStatus
from scripts.demo_policy import build_risky_confirmation_demo
from surface.base import Surface
from surface.models import (
    InteractionResult,
    LocatorBundle,
    LocatorResolutionEvidence,
    LocatorStrategy,
    NavigationResult,
    ReadResult,
    ScreenshotResult,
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


def target(name: str, role: str = "button") -> LocatorBundle:
    return LocatorBundle(
        primary=TargetLocator(
            strategy=LocatorStrategy.ROLE,
            value=name,
            role=role,
            exact=True,
        )
    )


class HandoffProbeSurface(Surface):
    def __init__(self) -> None:
        self.started = False
        self.url = "http://127.0.0.1/riverbank/review"
        self.identity = "probe-context-1:page-1"
        self.observations = 0
        self.calls: list[str] = []

    def session_identity(self) -> str:
        return self.identity

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.started = False

    async def navigate(self, url: str) -> NavigationResult:
        self.calls.append("navigate")
        self.url = url
        return NavigationResult(url=url, title="Probe")

    async def observe(self) -> SurfaceObservation:
        self.calls.append("observe")
        self.observations += 1
        return SurfaceObservation(url=self.url, title="Probe", visible_text="")

    async def click(self, click_target: LocatorBundle) -> InteractionResult:
        self.calls.append(f"click:{click_target.primary.value}")
        self.url = "http://127.0.0.1/riverbank/accounts?human_action=completed"
        locator = click_target.primary
        return InteractionResult(
            action="click",
            url=self.url,
            resolution=LocatorResolutionEvidence(
                selected_strategy=locator.strategy,
                selected_value=locator.value,
                selected_role=locator.role,
                fallback_index=0,
            ),
        )

    async def fill(self, fill_target: LocatorBundle, value: str) -> InteractionResult:
        del value
        return await self.click(fill_target)

    async def read(self, read_target: LocatorBundle) -> ReadResult:
        result = await self.click(read_target)
        return ReadResult(text="value", url=result.url, resolution=result.resolution)

    async def wait_for(self, wait_target: LocatorBundle) -> WaitResult:
        result = await self.click(wait_target)
        return WaitResult(url=result.url, resolution=result.resolution)

    async def screenshot(self, path: str | Path) -> ScreenshotResult:
        destination = Path(path).resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"probe-png")
        self.calls.append("screenshot")
        return ScreenshotResult(path=str(destination), url=self.url)

    async def current_url(self) -> str:
        return self.url

    async def page_title(self) -> str:
        return "Probe"


class RecordSink:
    def __init__(self) -> None:
        self.records: list[BaseModel] = []

    def append(self, record: BaseModel) -> None:
        self.records.append(record)


def request(tmp_path: Path) -> InterventionRequest:
    return InterventionRequest(
        intervention_id="intervention-00000000-0000-0000-0000-000000000001",
        run_id="run-00000000-0000-0000-0000-000000000001",
        capability_id="legacycore.member.lookup_savings_balance",
        capability_version="1.0.0",
        goal="Look up a member savings balance.",
        current_step_id="confirm-account-closure",
        current_url="http://127.0.0.1/riverbank/review",
        reason_code="policy_confirmation_required",
        reason="An irreversible action requires explicit human confirmation.",
        risk=InterventionRisk.IRREVERSIBLE,
        screenshot_path=str(tmp_path / "before.png"),
        runtime_state="policy_rule:IRREVERSIBLE_CONFIRMATION_REQUIRED",
    )


def resolved(_: SurfaceObservation) -> HandoffValidation:
    return HandoffValidation(resolved=True, message="Expected state reached.")


def test_valid_control_state_transitions_are_explicit() -> None:
    session = HandoffSession(HandoffProbeSurface())
    session.transition(ControlState.PAUSED_FOR_HUMAN)
    session.transition(ControlState.HUMAN)
    session.transition(ControlState.RETURNING_TO_AUTOMATION)
    session.transition(ControlState.AUTOMATION)

    assert session.state == ControlState.AUTOMATION
    assert [item.to_state for item in session.transitions] == [
        ControlState.PAUSED_FOR_HUMAN,
        ControlState.HUMAN,
        ControlState.RETURNING_TO_AUTOMATION,
        ControlState.AUTOMATION,
    ]


def test_illegal_control_state_transition_is_rejected() -> None:
    session = HandoffSession(HandoffProbeSurface())
    with pytest.raises(IllegalControlTransitionError, match="illegal control transition"):
        session.transition(ControlState.HUMAN)


def test_intervention_request_serialization_is_typed_and_secret_free(
    tmp_path: Path,
) -> None:
    serialized = request(tmp_path).model_dump(mode="json")

    assert serialized["current_control_owner"] == "AUTOMATION"
    assert serialized["risk"] == "irreversible"
    assert serialized["reason_code"] == "policy_confirmation_required"
    for forbidden in ("cookie", "authorization", "api_key", "browser_storage"):
        assert forbidden not in serialized


@pytest.mark.asyncio
async def test_automation_pauses_before_human_receives_control(tmp_path: Path) -> None:
    surface = HandoffProbeSurface()
    observed_states: list[ControlState] = []

    async def inspect(human_surface: HumanOwnedSurface) -> None:
        observed_states.append(human_surface.session.state)

    controller = HandoffController(
        surface=surface,
        operator=ScriptedOperator(action=inspect),
    )
    await controller.handoff(
        request(tmp_path),
        before_screenshot_path=tmp_path / "before.png",
        after_screenshot_path=tmp_path / "after.png",
        validate=resolved,
    )

    assert observed_states == [ControlState.HUMAN]
    assert controller.session.transitions[0].to_state == ControlState.PAUSED_FOR_HUMAN


@pytest.mark.asyncio
async def test_human_receives_same_live_surface_and_session_identity(
    tmp_path: Path,
) -> None:
    surface = HandoffProbeSurface()
    operator = ScriptedOperator()
    controller = HandoffController(surface=surface, operator=operator)
    outcome = await controller.handoff(
        request(tmp_path),
        before_screenshot_path=tmp_path / "before.png",
        after_screenshot_path=tmp_path / "after.png",
        validate=resolved,
    )

    assert controller.live_surface is surface
    assert operator.session_identities == [surface.session_identity()]
    assert outcome.session_identity_before == outcome.session_identity_after


@pytest.mark.asyncio
async def test_automation_action_is_rejected_while_human_owns_control(
    tmp_path: Path,
) -> None:
    surface = HandoffProbeSurface()
    rejected: list[bool] = []
    controller: HandoffController

    async def contend(_: HumanOwnedSurface) -> None:
        with pytest.raises(AutomationControlError, match="automation cannot click"):
            await controller.automation_surface.click(target("Forbidden"))
        rejected.append(True)

    controller = HandoffController(
        surface=surface,
        operator=ScriptedOperator(action=contend),
    )
    await controller.handoff(
        request(tmp_path),
        before_screenshot_path=tmp_path / "before.png",
        after_screenshot_path=tmp_path / "after.png",
        validate=resolved,
    )

    assert rejected == [True]
    assert "click:Forbidden" not in surface.calls


@pytest.mark.asyncio
async def test_scripted_operator_resume_returns_ownership_to_automation(
    tmp_path: Path,
) -> None:
    controller = HandoffController(
        surface=HandoffProbeSurface(),
        operator=ScriptedOperator(decision=OperatorDecision.RESUME),
    )
    outcome = await controller.handoff(
        request(tmp_path),
        before_screenshot_path=tmp_path / "before.png",
        after_screenshot_path=tmp_path / "after.png",
        validate=resolved,
    )

    assert outcome.code == HandoffOutcomeCode.RESUMED_AFTER_HUMAN
    assert controller.session.state == ControlState.AUTOMATION


@pytest.mark.asyncio
async def test_scripted_operator_abort_never_returns_control_to_automation(
    tmp_path: Path,
) -> None:
    controller = HandoffController(
        surface=HandoffProbeSurface(),
        operator=ScriptedOperator(decision=OperatorDecision.ABORT),
    )
    outcome = await controller.handoff(
        request(tmp_path),
        before_screenshot_path=tmp_path / "before.png",
        after_screenshot_path=tmp_path / "after.png",
        validate=resolved,
    )

    assert outcome.code == HandoffOutcomeCode.HUMAN_ABORTED
    assert controller.session.state == ControlState.ABORTED
    assert ControlState.RETURNING_TO_AUTOMATION not in [
        item.to_state for item in controller.session.transitions
    ]


@pytest.mark.asyncio
async def test_post_handoff_observation_precedes_automation_resume(
    tmp_path: Path,
) -> None:
    surface = HandoffProbeSurface()
    controller = HandoffController(surface=surface, operator=ScriptedOperator())
    outcome = await controller.handoff(
        request(tmp_path),
        before_screenshot_path=tmp_path / "before.png",
        after_screenshot_path=tmp_path / "after.png",
        validate=resolved,
    )

    assert outcome.post_handoff_observed is True
    assert surface.observations == 1
    assert controller.session.transitions[-2].to_state == ControlState.RETURNING_TO_AUTOMATION
    assert controller.session.transitions[-1].to_state == ControlState.AUTOMATION


@pytest.mark.asyncio
async def test_unresolved_post_handoff_state_does_not_resume(tmp_path: Path) -> None:
    controller = HandoffController(
        surface=HandoffProbeSurface(),
        operator=ScriptedOperator(),
    )
    outcome = await controller.handoff(
        request(tmp_path),
        before_screenshot_path=tmp_path / "before.png",
        after_screenshot_path=tmp_path / "after.png",
        validate=lambda _: HandoffValidation(
            resolved=False,
            message="Condition remains unresolved.",
            runtime_state="SESSION_EXPIRED",
        ),
    )

    assert outcome.code == HandoffOutcomeCode.ESCALATION_REMAINS_ACTIVE
    assert controller.session.state == ControlState.PAUSED_FOR_HUMAN


@pytest.mark.asyncio
async def test_handoff_evidence_has_same_run_id_and_before_after_screenshots(
    tmp_path: Path,
) -> None:
    sink = RecordSink()
    controller = HandoffController(
        surface=HandoffProbeSurface(),
        operator=ScriptedOperator(),
    )
    controller.bind_evidence(sink)
    handoff_request = request(tmp_path)
    outcome = await controller.handoff(
        handoff_request,
        before_screenshot_path=tmp_path / "before.png",
        after_screenshot_path=tmp_path / "after.png",
        validate=resolved,
    )

    assert sink.records
    assert {record.run_id for record in sink.records} == {handoff_request.run_id}
    assert Path(outcome.screenshot_before or "").read_bytes() == b"probe-png"
    assert Path(outcome.screenshot_after or "").read_bytes() == b"probe-png"


@pytest.fixture(scope="session")
def handoff_server_url() -> Iterator[str]:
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
        pytest.fail("Local handoff test server did not start")

    yield f"http://127.0.0.1:{port}"

    server.should_exit = True
    thread.join(timeout=5)
    listener.close()
    assert not thread.is_alive()


async def run_handoff_scenario(
    *,
    scenario: str,
    action_name: str | None,
    action_role: str,
    capability: CapabilityArtifact,
    base_url: str,
    tmp_path: Path,
    decision: OperatorDecision = OperatorDecision.RESUME,
) -> tuple:
    if scenario == "risky_confirmation":
        capability = build_risky_confirmation_demo(capability)

    async def human_action(surface: HumanOwnedSurface) -> None:
        assert action_name is not None
        await surface.click(target(action_name, action_role))

    operator = ScriptedOperator(
        decision=decision,
        action=human_action if action_name is not None else None,
    )
    surface = PlaywrightWebSurface(
        PlaywrightSurfaceConfig(
            headless=True,
            action_timeout_ms=1_500,
            navigation_timeout_ms=6_000,
        )
    )
    controller = HandoffController(surface=surface, operator=operator)
    runner = ReplayExecutor(
        surface=surface,
        handoff_controller=controller,
        config=ReplayExecutorConfig(
            evidence_path=tmp_path / f"{scenario}.jsonl",
            final_screenshot_path=tmp_path / f"{scenario}-final.png",
            handoff_before_screenshot_path=tmp_path / f"{scenario}-before.png",
            handoff_after_screenshot_path=tmp_path / f"{scenario}-after.png",
            overall_timeout_seconds=20,
        ),
    )
    result = await runner.run(
        capability,
        ReplayInvocation(
            capability_path=CAPABILITY_PATH,
            parameters={"member_id": "10001"},
            target_url=f"{base_url}/riverbank/?scenario={scenario}",
        ),
    )
    records = [
        json.loads(line)
        for line in Path(result.evidence_path).read_text().splitlines()
    ]
    return result, records, controller, operator, surface


@pytest.mark.asyncio
async def test_risky_confirmation_completes_only_after_human_action(
    handoff_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    capability = load_capability_artifact(CAPABILITY_PATH)
    artifact_before = CAPABILITY_PATH.read_bytes()
    result, records, controller, operator, surface = await run_handoff_scenario(
        scenario="risky_confirmation",
        action_name="Confirm Account Closure",
        action_role="button",
        capability=capability,
        base_url=handoff_server_url,
        tmp_path=tmp_path,
    )

    assert result.status == ReplayStatus.SUCCESS
    assert result.outputs == {"savings_balance": "$5,231.42"}
    assert result.steps_executed == 6
    assert result.llm_calls == 0
    assert result.handoffs[0].code == HandoffOutcomeCode.RESUMED_AFTER_HUMAN
    assert result.handoffs[0].session_identity_before == result.handoffs[0].session_identity_after
    assert not any(
        record.get("event") == "step"
        and record.get("step_id") == "confirm-account-closure"
        for record in records
    )
    resumed_index = next(
        index for index, record in enumerate(records)
        if record["event"] == "automation_resumed"
    )
    assert any(
        record["event"] == "policy_decision" and record["action"] in {"read", "wait"}
        for record in records[resumed_index + 1 :]
    )
    assert {record["run_id"] for record in records} == {result.run_id}
    assert operator.session_identities == [result.handoffs[0].session_identity_before]
    assert controller.live_surface is surface
    assert surface.is_started is False
    assert CAPABILITY_PATH.read_bytes() == artifact_before


@pytest.mark.asyncio
async def test_unexpected_dialog_resumes_same_session_after_human_dismissal(
    handoff_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result, records, _, _, _ = await run_handoff_scenario(
        scenario="unexpected_dialog",
        action_name="Acknowledge",
        action_role="button",
        capability=load_capability_artifact(CAPABILITY_PATH),
        base_url=handoff_server_url,
        tmp_path=tmp_path,
    )

    assert result.status == ReplayStatus.SUCCESS
    assert result.outputs == {"savings_balance": "$5,231.42"}
    assert result.handoffs[0].post_handoff_observed is True
    assert any(record["event"] == "post_handoff_observation" for record in records)
    assert result.llm_calls == 0


@pytest.mark.asyncio
async def test_session_expired_routes_through_handoff_but_does_not_fake_login(
    handoff_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result, records, controller, _, _ = await run_handoff_scenario(
        scenario="session_expired",
        action_name="Return to Start",
        action_role="link",
        capability=load_capability_artifact(CAPABILITY_PATH),
        base_url=handoff_server_url,
        tmp_path=tmp_path,
    )

    assert result.status == ReplayStatus.ESCALATION_REQUIRED
    assert result.handoffs[0].code == HandoffOutcomeCode.ESCALATION_REMAINS_ACTIVE
    assert result.handoffs[0].post_handoff_observed is True
    assert controller.session.state == ControlState.PAUSED_FOR_HUMAN
    assert any(record["event"] == "post_handoff_observation" for record in records)
    assert result.llm_calls == 0


@pytest.mark.asyncio
async def test_human_abort_returns_structured_result_and_closes_browser(
    handoff_server_url: str,
    tmp_path: Path,
) -> None:
    result, records, controller, _, surface = await run_handoff_scenario(
        scenario="unexpected_dialog",
        action_name=None,
        action_role="button",
        decision=OperatorDecision.ABORT,
        capability=load_capability_artifact(CAPABILITY_PATH),
        base_url=handoff_server_url,
        tmp_path=tmp_path,
    )

    assert result.status == ReplayStatus.FAILURE
    assert result.failure is not None
    assert result.failure.failure_type == "HumanAbortedError"
    assert result.handoffs[0].code == HandoffOutcomeCode.HUMAN_ABORTED
    assert controller.session.state == ControlState.ABORTED
    assert any(record["event"] == "human_aborted" for record in records)
    assert not any(record["event"] == "automation_resumed" for record in records)
    assert surface.is_started is False
