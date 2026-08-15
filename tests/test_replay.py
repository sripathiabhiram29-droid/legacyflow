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
from policy.engine import PolicyEngine
from policy.models import PolicyConfig, PolicyDecisionType, PolicyRiskClass
from replay.executor import ReplayExecutor
from replay.extraction import extract_table_cell
from replay.models import ReplayExecutorConfig, ReplayInvocation
from replay.results import ReplayStatus
from replay.validation import resolve_step_value, validate_invocation
from replay.errors import ReplayValidationError
from surface.base import Surface
from surface.errors import TargetNotFoundError
from surface.models import (
    InteractionResult,
    LocatorBundle,
    LocatorResolutionEvidence,
    NavigationResult,
    ReadResult,
    ScreenshotResult,
    SurfaceObservation,
    WaitResult,
)
from surface.playwright_surface import PlaywrightSurfaceConfig, PlaywrightWebSurface


PROJECT_ROOT = Path(__file__).resolve().parent.parent
CAPABILITY_PATH = (
    PROJECT_ROOT
    / "capabilities"
    / "legacycore.member.lookup_savings_balance.v1.json"
)
TABLE_TEXT = (
    "Account Type\tAccount Number\tCurrent Balance\tAccount Action\n"
    "Checking Account\t****1002\t$7,105.20\tSummary\n"
    "Savings Account\t****1002\t$8,421.10\tOpen Savings Account"
)


def resolution(target: LocatorBundle, fallback_index: int = 0):
    locator = target.ordered()[fallback_index]
    return LocatorResolutionEvidence(
        selected_strategy=locator.strategy,
        selected_value=locator.value,
        selected_role=locator.role,
        fallback_index=fallback_index,
    )


class RecordingSurface(Surface):
    def __init__(
        self,
        *,
        table_text: str = TABLE_TEXT,
        fail_target: str | None = None,
        checkpoint_visible: bool = True,
        fallback_target: str | None = None,
    ) -> None:
        self.table_text = table_text
        self.fail_target = fail_target
        self.checkpoint_visible = checkpoint_visible
        self.fallback_target = fallback_target
        self.started = False
        self.stopped = False
        self.url = "about:blank"
        self.calls: list[tuple[str, str | None]] = []
        self.member_id = ""

    async def start(self) -> None:
        self.started = True
        self.stopped = False

    async def stop(self) -> None:
        self.started = False
        self.stopped = True

    async def navigate(self, url: str) -> NavigationResult:
        self.calls.append(("navigate", url))
        self.url = url
        return NavigationResult(url=self.url, title="LegacyFlow")

    async def observe(self) -> SurfaceObservation:
        return SurfaceObservation(url=self.url, title="LegacyFlow", visible_text="")

    def _result(self, action: str, target: LocatorBundle) -> InteractionResult:
        name = target.primary.value
        self.calls.append((action, name))
        if name == self.fail_target:
            raise TargetNotFoundError(
                action=action,
                target=target,
                current_url=self.url,
                timeout_ms=250,
            )
        fallback_index = 1 if name == self.fallback_target else 0
        return InteractionResult(
            action=action,
            url=self.url,
            resolution=resolution(target, fallback_index),
        )

    async def click(self, target: LocatorBundle) -> InteractionResult:
        result = self._result("click", target)
        if target.primary.value == "Member Search":
            self.url = "http://example.test/riverbank/search?scenario=normal"
        elif target.primary.value == "Search Member":
            self.url = (
                f"http://example.test/riverbank/members/{self.member_id}"
                "?scenario=normal"
            )
        elif target.primary.value == "View Accounts":
            self.url = (
                f"http://example.test/riverbank/members/{self.member_id}/accounts"
                "?scenario=normal"
            )
        return result.model_copy(update={"url": self.url})

    async def fill(self, target: LocatorBundle, value: str) -> InteractionResult:
        self.member_id = value
        self.calls.append(("fill_value", value))
        return self._result("fill", target)

    async def read(self, target: LocatorBundle) -> ReadResult:
        self.calls.append(("read", target.primary.value))
        if target.primary.value == self.fail_target:
            raise TargetNotFoundError(
                action="read",
                target=target,
                current_url=self.url,
                timeout_ms=250,
            )
        return ReadResult(
            text=self.table_text,
            url=self.url,
            resolution=resolution(target),
        )

    async def wait_for(self, target: LocatorBundle) -> WaitResult:
        self.calls.append(("wait_for", target.primary.value))
        if not self.checkpoint_visible:
            raise TargetNotFoundError(
                action="wait_for",
                target=target,
                current_url=self.url,
                timeout_ms=250,
            )
        return WaitResult(url=self.url, resolution=resolution(target))

    async def screenshot(self, path: str | Path) -> ScreenshotResult:
        destination = Path(path).resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"fake-png")
        self.calls.append(("screenshot", str(destination)))
        return ScreenshotResult(path=str(destination), url=self.url)

    async def current_url(self) -> str:
        return self.url

    async def page_title(self) -> str:
        return "LegacyFlow"


@pytest.fixture
def capability() -> CapabilityArtifact:
    return load_capability_artifact(CAPABILITY_PATH)


def invocation(parameters: dict | None = None, target: str = "http://example.test"):
    return ReplayInvocation(
        capability_path=CAPABILITY_PATH,
        parameters=(
            parameters if parameters is not None else {"member_id": "10002"}
        ),
        target_url=target,
    )


def executor(surface: Surface, tmp_path: Path) -> ReplayExecutor:
    test_policy = PolicyEngine(
        PolicyConfig(
            allowed_origins=("http://example.test", "http://127.0.0.1"),
            allow_any_loopback_port=True,
            allowed_route_prefixes=("/",),
            allowed_actions=("navigate", "click", "fill", "read", "wait"),
            risk_decisions={
                PolicyRiskClass.READ_ONLY: PolicyDecisionType.ALLOW,
                PolicyRiskClass.REVERSIBLE_WRITE: (
                    PolicyDecisionType.REQUIRE_CONFIRMATION
                ),
                PolicyRiskClass.IRREVERSIBLE: (
                    PolicyDecisionType.REQUIRE_CONFIRMATION
                ),
            },
        )
    )
    return ReplayExecutor(
        surface=surface,
        config=ReplayExecutorConfig(
            evidence_path=tmp_path / "replay.jsonl",
            final_screenshot_path=tmp_path / "replay.png",
            overall_timeout_seconds=5,
        ),
        policy_engine=test_policy,
    )


def test_valid_replay_invocation(capability: CapabilityArtifact) -> None:
    validate_invocation(capability, invocation())


@pytest.mark.parametrize(
    ("parameters", "message"),
    [
        ({}, "missing required inputs"),
        ({"member_id": "10002", "extra": "value"}, "unknown inputs"),
    ],
)
def test_invalid_invocation_is_rejected_before_browser_launch(
    capability: CapabilityArtifact,
    parameters: dict,
    message: str,
) -> None:
    with pytest.raises(ReplayValidationError, match=message):
        validate_invocation(capability, invocation(parameters))


def test_wrong_parameter_type_is_rejected(capability: CapabilityArtifact) -> None:
    with pytest.raises(ReplayValidationError, match="expected string"):
        validate_invocation(capability, invocation({"member_id": 10002}))


def test_parameter_substitution_uses_invocation_value(
    capability: CapabilityArtifact,
) -> None:
    fill_step = next(step for step in capability.steps if step.action == "fill")
    assert resolve_step_value(fill_step.value, {"member_id": "10002"}) == "10002"


@pytest.mark.asyncio
async def test_replay_executes_steps_in_exact_order_and_substitutes_parameter(
    capability: CapabilityArtifact,
    tmp_path: Path,
) -> None:
    surface = RecordingSurface()
    result = await executor(surface, tmp_path).run(capability, invocation())

    assert result.status == ReplayStatus.SUCCESS
    assert result.steps_executed == 4
    assert surface.calls[:6] == [
        ("navigate", "http://example.test/"),
        ("click", "Member Search"),
        ("fill_value", "10002"),
        ("fill", "Member ID:"),
        ("click", "Search Member"),
        ("click", "View Accounts"),
    ]
    assert surface.stopped is True


@pytest.mark.asyncio
async def test_locator_bundle_order_and_runtime_fallback_are_recorded(
    capability: CapabilityArtifact,
    tmp_path: Path,
) -> None:
    first_target = capability.steps[0].target
    assert [locator.value for locator in first_target.ordered()] == [
        "Member Search",
        "Member Search",
    ]
    runner = executor(
        RecordingSurface(fallback_target="Member Search"),
        tmp_path,
    )
    result = await runner.run(capability, invocation())
    evidence = [json.loads(line) for line in runner.evidence.path.read_text().splitlines()]

    assert result.status == ReplayStatus.SUCCESS
    first_step = next(record for record in evidence if record["event"] == "step")
    assert first_step["resolved_locator"]["fallback_index"] == 1
    assert first_step["resolved_locator"]["selected_strategy"] == "text"


def test_table_cell_extraction_returns_exact_configured_value(
    capability: CapabilityArtifact,
) -> None:
    extraction = capability.output_extractions[0]
    assert extract_table_cell(TABLE_TEXT, extraction) == "$8,421.10"


@pytest.mark.asyncio
async def test_success_requires_checkpoint_visibility(
    capability: CapabilityArtifact,
    tmp_path: Path,
) -> None:
    result = await executor(
        RecordingSurface(checkpoint_visible=False),
        tmp_path,
    ).run(capability, invocation())

    assert result.status == ReplayStatus.CHECKPOINT_FAILURE
    assert result.outputs == {"savings_balance": "$8,421.10"}
    assert result.failure is not None
    assert result.failure.action == "checkpoint"


@pytest.mark.asyncio
async def test_target_failure_is_structured_and_has_all_locator_attempts(
    capability: CapabilityArtifact,
    tmp_path: Path,
) -> None:
    result = await executor(
        RecordingSurface(fail_target="Search Member"),
        tmp_path,
    ).run(capability, invocation())

    assert result.status == ReplayStatus.SURFACE_FAILURE
    assert result.steps_executed == 2
    assert result.failure is not None
    assert result.failure.failure_type == "TargetNotFoundError"
    assert result.failure.step_id == "click-search-member"
    assert result.failure.current_url is not None
    assert [attempt.fallback_index for attempt in result.failure.locator_attempts] == [
        0,
        1,
    ]


@pytest.mark.asyncio
async def test_replay_does_not_modify_capability_artifact(
    capability: CapabilityArtifact,
    tmp_path: Path,
) -> None:
    before_file = CAPABILITY_PATH.read_bytes()
    before_model = capability.model_dump_json()
    result = await executor(RecordingSurface(), tmp_path).run(
        capability,
        invocation(),
    )

    assert result.status == ReplayStatus.SUCCESS
    assert CAPABILITY_PATH.read_bytes() == before_file
    assert capability.model_dump_json() == before_model


def test_replay_package_has_no_model_provider_dependency() -> None:
    imported_modules: set[str] = set()
    source = ""
    for path in sorted((PROJECT_ROOT / "replay").glob("*.py")):
        file_source = path.read_text(encoding="utf-8")
        source += file_source
        tree = ast.parse(file_source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_modules.add(node.module)

    assert not any(module == "openai" for module in imported_modules)
    assert "discovery.llm" not in imported_modules
    for forbidden_name in (
        "LLMClient",
        "OpenAIClient",
        "ScriptedLLMClient",
    ):
        assert forbidden_name not in source


@pytest.mark.asyncio
async def test_replay_works_with_openai_key_unset(
    capability: CapabilityArtifact,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result = await executor(RecordingSurface(), tmp_path).run(
        capability,
        invocation(),
    )

    assert "OPENAI_API_KEY" not in os.environ
    assert result.status == ReplayStatus.SUCCESS
    assert result.llm_calls == 0


@pytest.mark.asyncio
async def test_replay_validation_failure_does_not_start_surface(
    capability: CapabilityArtifact,
    tmp_path: Path,
) -> None:
    surface = RecordingSurface()
    result = await executor(surface, tmp_path).run(
        capability,
        invocation({}),
    )

    assert result.status == ReplayStatus.VALIDATION_FAILURE
    assert surface.started is False
    assert surface.calls == []


@pytest.mark.asyncio
async def test_replay_generates_jsonl_evidence_and_final_screenshot(
    capability: CapabilityArtifact,
    tmp_path: Path,
) -> None:
    runner = executor(RecordingSurface(), tmp_path)
    result = await runner.run(capability, invocation())
    records = [json.loads(line) for line in runner.evidence.path.read_text().splitlines()]

    assert result.status == ReplayStatus.SUCCESS
    assert runner.evidence.path.is_file()
    assert [
        record["event"]
        for record in records
        if record["event"] != "policy_decision"
    ] == [
        "step",
        "step",
        "step",
        "step",
        "extraction",
        "checkpoint",
        "result",
    ]
    policy_records = [
        record for record in records if record["event"] == "policy_decision"
    ]
    assert len(policy_records) == 7
    assert all(record["decision"] == "allow" for record in policy_records)
    assert Path(result.screenshot_path or "").read_bytes() == b"fake-png"
    assert records[-1]["llm_calls"] == 0
    assert "parameters" not in records[-1]


@pytest.fixture(scope="session")
def replay_server_url() -> Iterator[str]:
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
        pytest.fail("Local replay test server did not start")

    yield f"http://127.0.0.1:{port}"

    server.should_exit = True
    thread.join(timeout=5)
    listener.close()
    assert not thread.is_alive(), "Local replay test server did not stop"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("member_id", "expected_balance"),
    [
        ("10002", "$8,421.10"),
        ("10003", "$12,505.63"),
    ],
)
async def test_real_replay_is_parameterized_and_closes_browser(
    capability: CapabilityArtifact,
    replay_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    member_id: str,
    expected_balance: str,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    surface = PlaywrightWebSurface(
        PlaywrightSurfaceConfig(
            headless=True,
            action_timeout_ms=1_500,
            navigation_timeout_ms=6_000,
        )
    )
    runner = executor(surface, tmp_path / member_id)
    result = await runner.run(
        capability,
        invocation(
            {"member_id": member_id},
            f"{replay_server_url}/riverbank/?scenario=normal",
        ),
    )

    assert result.status == ReplayStatus.SUCCESS
    assert result.outputs == {"savings_balance": expected_balance}
    assert result.steps_executed == 4
    assert result.llm_calls == 0
    assert Path(result.evidence_path).is_file()
    assert Path(result.screenshot_path or "").stat().st_size > 0
    assert surface.is_started is False
