import asyncio
import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from openai import OpenAIError
from openai.lib._parsing._responses import type_to_text_format_param
from pydantic import SecretStr, ValidationError

from discovery.agent import DiscoveryAgent, DiscoveryAgentConfig
from discovery.llm import (
    LLMClient,
    ModelConfigurationError,
    ModelProviderError,
    OpenAIClientConfig,
    OpenAIResponsesClient,
    ScriptedLLMClient,
)
from discovery.models import (
    ClickDecision,
    DiscoveryDecisionRequest,
    DiscoveryDecisionEnvelope,
    DiscoveryGoal,
    DiscoveryOutput,
    DiscoveryResult,
    DiscoveryStatus,
    FillDecision,
    FinishDecision,
    LLMDecisionResult,
    NavigateDecision,
    ReadDecision,
    WaitDecision,
)
from discovery.stopping import DiscoveryLimits
from scripts.discover import print_result
from surface.base import Surface
from surface.errors import SurfaceNavigationError, TargetNotFoundError
from surface.locators import SurfaceTarget
from surface.models import (
    InteractionResult,
    LocatorBundle,
    LocatorResolutionEvidence,
    LocatorStrategy,
    NavigationResult,
    ObservedControl,
    ReadResult,
    ScreenshotResult,
    SurfaceObservation,
    TargetLocator,
    WaitResult,
)


GOAL_TEXT = "Look up member 10001 and return their current savings balance."
TARGET_URL = "http://127.0.0.1:8000/riverbank/"


def target(role: str, name: str) -> TargetLocator:
    return TargetLocator(
        strategy=LocatorStrategy.ROLE,
        role=role,
        value=name,
    )


def finish(balance: str = "$5,231.42") -> FinishDecision:
    return FinishDecision(
        action="finish",
        reason="The requested balance is reliably visible.",
        outputs=(DiscoveryOutput(key="balance", value=balance),),
    )


class RecordingSurface(Surface):
    def __init__(
        self,
        *,
        fail_navigation: bool = False,
        fail_click: bool = False,
    ) -> None:
        self.started = False
        self.stopped = False
        self.url = "about:blank"
        self.revision = 0
        self.fail_navigation = fail_navigation
        self.fail_click = fail_click
        self.clicks: list[SurfaceTarget] = []
        self.fills: list[tuple[SurfaceTarget, str]] = []
        self.reads: list[SurfaceTarget] = []
        self.waits: list[SurfaceTarget] = []

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True
        self.started = False

    async def navigate(self, url: str) -> NavigationResult:
        if self.fail_navigation:
            raise SurfaceNavigationError(action="navigate", current_url=self.url)
        self.url = url
        self.revision += 1
        return NavigationResult(url=url, title="LegacyCore")

    async def observe(self) -> SurfaceObservation:
        return SurfaceObservation(
            url=self.url,
            title="LegacyCore",
            visible_text=f"Member Search state {self.revision}",
            controls=(
                ObservedControl(
                    kind="button",
                    role="button",
                    name="Search Member",
                    text="Search Member",
                    enabled=True,
                    visible=True,
                ),
            ),
            headings=("Member Search",),
        )

    async def click(self, selected: SurfaceTarget) -> InteractionResult:
        self.clicks.append(selected)
        if self.fail_click:
            raise TargetNotFoundError(
                action="click",
                target=selected,
                current_url=self.url,
                timeout_ms=500,
            )
        self.revision += 1
        return InteractionResult(
            action="click",
            url=self.url,
            resolution=self._evidence(selected),
        )

    async def fill(
        self,
        selected: SurfaceTarget,
        value: str,
    ) -> InteractionResult:
        self.fills.append((selected, value))
        self.revision += 1
        return InteractionResult(
            action="fill",
            url=self.url,
            resolution=self._evidence(selected),
        )

    async def read(self, selected: SurfaceTarget) -> ReadResult:
        self.reads.append(selected)
        return ReadResult(
            text="$5,231.42",
            url=self.url,
            resolution=self._evidence(selected),
        )

    async def wait_for(self, selected: SurfaceTarget) -> WaitResult:
        self.waits.append(selected)
        self.revision += 1
        return WaitResult(
            url=self.url,
            resolution=self._evidence(selected),
        )

    async def screenshot(self, path: str | Path) -> ScreenshotResult:
        destination = Path(path).resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"fake-png")
        return ScreenshotResult(path=str(destination), url=self.url)

    async def current_url(self) -> str:
        return self.url

    async def page_title(self) -> str:
        return "LegacyCore"

    @staticmethod
    def _evidence(selected: SurfaceTarget) -> LocatorResolutionEvidence:
        locator = selected.primary if isinstance(selected, LocatorBundle) else selected
        return LocatorResolutionEvidence(
            selected_strategy=locator.strategy,
            selected_value=locator.value,
            selected_role=locator.role,
            fallback_index=0,
        )


def goal() -> DiscoveryGoal:
    return DiscoveryGoal(goal=GOAL_TEXT, target_url=TARGET_URL)


def make_agent(
    tmp_path: Path,
    surface: RecordingSurface,
    llm: LLMClient,
    *,
    limits: DiscoveryLimits | None = None,
) -> DiscoveryAgent:
    return DiscoveryAgent(
        surface=surface,
        llm=llm,
        config=DiscoveryAgentConfig(
            limits=limits or DiscoveryLimits(unchanged_observation_limit=10),
            transcript_path=tmp_path / "discovery.jsonl",
        ),
    )


def test_discovery_accepts_a_natural_language_goal() -> None:
    request = goal()

    assert request.goal == GOAL_TEXT
    assert str(request.target_url) == TARGET_URL


@pytest.mark.asyncio
async def test_structured_observation_is_sent_to_llm(
    tmp_path: Path,
) -> None:
    llm = ScriptedLLMClient([finish()])
    result = await make_agent(tmp_path, RecordingSurface(), llm).run(goal())

    assert result.status == DiscoveryStatus.SUCCESS
    assert llm.requests[0].observation.title == "LegacyCore"
    assert llm.requests[0].observation.controls[0].name == "Search Member"


@pytest.mark.asyncio
async def test_valid_click_decision_executes_through_surface(
    tmp_path: Path,
) -> None:
    surface = RecordingSurface()
    decision = ClickDecision(
        action="click",
        target=target("button", "Search Member"),
        reason="Submit the populated search form.",
    )

    result = await make_agent(
        tmp_path,
        surface,
        ScriptedLLMClient([decision, finish()]),
    ).run(goal())

    assert result.status == DiscoveryStatus.SUCCESS
    assert surface.clicks == [decision.target]


@pytest.mark.asyncio
async def test_external_model_navigation_is_policy_blocked_before_surface(
    tmp_path: Path,
) -> None:
    surface = RecordingSurface()
    decision = NavigateDecision(
        action="navigate",
        url="https://example.com/",
        reason="Attempt to leave the configured application.",
    )

    result = await make_agent(
        tmp_path,
        surface,
        ScriptedLLMClient([decision]),
    ).run(goal())
    transcript = (tmp_path / "discovery.jsonl").read_text(encoding="utf-8")

    assert result.status == DiscoveryStatus.POLICY_BLOCKED
    assert surface.url == TARGET_URL
    assert "ORIGIN_NOT_ALLOWED" in transcript
    assert '"decision":"block"' in transcript


@pytest.mark.asyncio
async def test_valid_fill_decision_executes_through_surface(
    tmp_path: Path,
) -> None:
    surface = RecordingSurface()
    decision = FillDecision(
        action="fill",
        target=TargetLocator(strategy="label", value="Member ID:"),
        value="10001",
        reason="Populate the member identifier from the goal.",
    )

    result = await make_agent(
        tmp_path,
        surface,
        ScriptedLLMClient([decision, finish()]),
    ).run(goal())

    assert result.status == DiscoveryStatus.SUCCESS
    assert surface.fills == [(decision.target, "10001")]


@pytest.mark.asyncio
async def test_valid_read_decision_executes_and_reaches_recent_history(
    tmp_path: Path,
) -> None:
    surface = RecordingSurface()
    llm = ScriptedLLMClient(
        [
            ReadDecision(
                action="read",
                target=TargetLocator(
                    strategy="css",
                    value='[data-field="savings-balance"]',
                ),
                reason="Read the requested balance.",
            ),
            finish(),
        ]
    )

    result = await make_agent(tmp_path, surface, llm).run(goal())

    assert result.status == DiscoveryStatus.SUCCESS
    assert len(surface.reads) == 1
    assert llm.requests[1].recent_history[-1].read_text == "$5,231.42"


@pytest.mark.asyncio
async def test_finish_decision_returns_structured_success(tmp_path: Path) -> None:
    surface = RecordingSurface()

    result = await make_agent(
        tmp_path,
        surface,
        ScriptedLLMClient([finish()]),
    ).run(goal())

    assert result.status == DiscoveryStatus.SUCCESS
    assert result.outputs == {"balance": "$5,231.42"}
    assert result.steps_executed == 1
    assert surface.stopped is True


@pytest.mark.asyncio
async def test_malformed_model_output_is_rejected_and_can_recover(
    tmp_path: Path,
) -> None:
    llm = ScriptedLLMClient(
        [
            {"action": "fill", "reason": "Missing required fields."},
            finish(),
        ]
    )

    result = await make_agent(tmp_path, RecordingSurface(), llm).run(goal())
    transcript = (tmp_path / "discovery.jsonl").read_text(encoding="utf-8")

    assert result.status == DiscoveryStatus.SUCCESS
    assert result.steps_executed == 2
    assert "ModelOutputError" in transcript


@pytest.mark.asyncio
async def test_unknown_action_is_rejected_safely(tmp_path: Path) -> None:
    llm = ScriptedLLMClient(
        [
            {"action": "shell", "reason": "Not an allowed action."},
            finish(),
        ]
    )

    result = await make_agent(tmp_path, RecordingSurface(), llm).run(goal())

    assert result.status == DiscoveryStatus.SUCCESS
    assert result.steps_executed == 2
    assert llm.requests[1].recent_history[-1].action == "invalid"


@pytest.mark.asyncio
async def test_max_step_stopping_condition(tmp_path: Path) -> None:
    waits = [
        WaitDecision(
            action="wait",
            target=target("button", "Search Member"),
            reason="Wait for the current control.",
        )
        for _ in range(3)
    ]
    limits = DiscoveryLimits(
        max_steps=2,
        unchanged_observation_limit=10,
    )

    result = await make_agent(
        tmp_path,
        RecordingSurface(),
        ScriptedLLMClient(waits),
        limits=limits,
    ).run(goal())

    assert result.status == DiscoveryStatus.STUCK
    assert result.steps_executed == 2
    assert "Maximum step limit" in result.reason


@pytest.mark.asyncio
async def test_repeated_failed_action_triggers_stuck_detection(
    tmp_path: Path,
) -> None:
    repeated = ClickDecision(
        action="click",
        target=target("button", "Missing Control"),
        reason="Try the unresolved target.",
    )
    surface = RecordingSurface(fail_click=True)

    result = await make_agent(
        tmp_path,
        surface,
        ScriptedLLMClient([repeated, repeated, repeated, finish()]),
    ).run(goal())

    assert result.status == DiscoveryStatus.STUCK
    assert result.steps_executed == 3
    assert result.reason == "Repeated unresolved target"


@pytest.mark.asyncio
async def test_model_failure_returns_model_failure_result(tmp_path: Path) -> None:
    result = await make_agent(
        tmp_path,
        RecordingSurface(),
        ScriptedLLMClient([ModelProviderError("provider unavailable")]),
    ).run(goal())

    assert result.status == DiscoveryStatus.MODEL_FAILURE
    assert "ModelProviderError" in result.reason


def test_cli_prints_sanitized_model_failure(capsys: pytest.CaptureFixture[str]) -> None:
    provider_error = (
        'OpenAI provider error: {"error_class": "BadRequestError", '
        '"model": "gpt-5.6-terra", "request": "responses.parse", '
        '"status_code": 400}'
    )
    result = DiscoveryResult(
        status=DiscoveryStatus.MODEL_FAILURE,
        goal=GOAL_TEXT,
        steps_executed=1,
        transcript_path="evidence/stage3-discovery.jsonl",
        reason=f"Model failure (ModelProviderError): {provider_error}",
        model="gpt-5.6-terra",
    )

    print_result(result)

    captured = capsys.readouterr()
    assert provider_error in captured.err
    assert '"status": "model_failure"' in captured.out


@pytest.mark.asyncio
async def test_surface_failure_is_distinct_from_model_failure(
    tmp_path: Path,
) -> None:
    llm = ScriptedLLMClient([finish()])

    result = await make_agent(
        tmp_path,
        RecordingSurface(fail_navigation=True),
        llm,
    ).run(goal())

    assert result.status == DiscoveryStatus.SURFACE_FAILURE
    assert "SurfaceNavigationError" in result.reason
    assert llm.requests == []


def test_discovery_package_has_no_direct_browser_dependency() -> None:
    discovery_root = Path(__file__).resolve().parent.parent / "discovery"
    discovery_files = sorted(discovery_root.glob("*.py"))
    source = "\n".join(
        path.read_text(encoding="utf-8") for path in discovery_files
    ).lower()

    assert "playwright" not in source
    assert "page.locator" not in source
    assert "page.evaluate" not in source
    assert "eval(" not in source
    assert "subprocess" not in source
    assert "os.system" not in source

    def imported_roots(paths: list[Path]) -> set[str]:
        imports: set[str] = set()
        for path in paths:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imports.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imports.add(node.module.split(".")[0])
        return imports

    project_root = discovery_root.parent
    discovery_imports = imported_roots(discovery_files)
    legacy_imports = imported_roots(
        sorted((project_root / "legacy_bank").rglob("*.py"))
    )
    surface_imports = imported_roots(
        sorted((project_root / "surface").glob("*.py"))
    )
    assert "playwright" not in discovery_imports
    assert "discovery" not in legacy_imports
    assert "playwright" not in legacy_imports
    assert "discovery" not in surface_imports


@pytest.mark.asyncio
async def test_transcript_is_generated_without_api_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sentinel = "test-secret-that-must-never-be-written"
    monkeypatch.setenv("OPENAI_API_KEY", sentinel)

    result = await make_agent(
        tmp_path,
        RecordingSurface(),
        ScriptedLLMClient([finish()]),
    ).run(goal())
    transcript_path = Path(result.transcript_path)
    transcript = transcript_path.read_text(encoding="utf-8")

    assert transcript_path.exists()
    assert "\"decision\"" in transcript
    assert sentinel not in transcript


class HangingLLMClient:
    async def decide(
        self,
        request: DiscoveryDecisionRequest,
    ) -> LLMDecisionResult:
        await asyncio.sleep(0.2)
        return LLMDecisionResult(decision=finish(), model="never-reached")


@pytest.mark.asyncio
async def test_overall_timeout_is_enforced(tmp_path: Path) -> None:
    limits = DiscoveryLimits(
        overall_timeout_seconds=0.05,
        unchanged_observation_limit=10,
    )

    result = await make_agent(
        tmp_path,
        RecordingSurface(),
        HangingLLMClient(),
        limits=limits,
    ).run(goal())

    assert result.status == DiscoveryStatus.TIMEOUT
    assert result.steps_executed == 1


class FakeResponsesAPI:
    def __init__(self) -> None:
        self.kwargs = None

    async def parse(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(
            output_parsed=DiscoveryDecisionEnvelope(decision=finish()),
            model="gpt-test",
            usage=SimpleNamespace(
                input_tokens=100,
                output_tokens=20,
                total_tokens=120,
                input_tokens_details=SimpleNamespace(cached_tokens=10),
            ),
        )


class FakeOpenAIClient:
    def __init__(self) -> None:
        self.responses = FakeResponsesAPI()


class ProviderBadRequestError(OpenAIError):
    def __init__(self) -> None:
        super().__init__("Error code: 400")
        self.status_code = 400
        self.type = "invalid_request_error"
        self.code = None
        self.body = {
            "message": (
                "Invalid schema for response_format "
                "'DiscoveryDecisionEnvelope': In context="
                "('properties', 'decision'), 'oneOf' is not permitted. "
                "Authorization: Bearer sk-provider-secret-value "
                "Cookie: session=provider-cookie-secret "
                "OPENAI_API_KEY=provider-environment-secret"
            ),
            "type": "invalid_request_error",
            "code": None,
        }


class FailingResponsesAPI:
    async def parse(self, **kwargs):
        raise ProviderBadRequestError()


class FailingOpenAIClient:
    def __init__(self) -> None:
        self.responses = FailingResponsesAPI()


@pytest.mark.asyncio
async def test_real_provider_uses_strict_responses_api_without_storage(
    tmp_path: Path,
) -> None:
    fake_client = FakeOpenAIClient()
    provider = OpenAIResponsesClient(
        OpenAIClientConfig(
            api_key=SecretStr("not-a-real-key"),
            model="gpt-test",
        ),
        client=fake_client,
    )
    observation = await RecordingSurface().observe()
    request = DiscoveryDecisionRequest(
        goal=goal(),
        step=1,
        application_origin="http://127.0.0.1:8000",
        observation={
            "url": observation.url,
            "title": observation.title,
            "visible_text": observation.visible_text,
            "controls": observation.controls,
            "dialogs": observation.dialogs,
            "headings": observation.headings,
        },
    )

    result = await provider.decide(request)

    assert result.decision.action == "finish"
    assert result.usage.total_tokens == 120
    assert fake_client.responses.kwargs["text_format"] is DiscoveryDecisionEnvelope
    assert fake_client.responses.kwargs["store"] is False
    assert fake_client.responses.kwargs["text"] == {"verbosity": "low"}
    assert "verbosity" not in fake_client.responses.kwargs


def test_provider_schema_uses_supported_strict_responses_format() -> None:
    text_format = type_to_text_format_param(DiscoveryDecisionEnvelope)
    schema = text_format["schema"]
    encoded_schema = json.dumps(schema, sort_keys=True)

    assert text_format["type"] == "json_schema"
    assert text_format["strict"] is True
    assert schema["type"] == "object"
    assert "anyOf" in schema["properties"]["decision"]
    assert '"oneOf"' not in encoded_schema
    assert '"discriminator"' not in encoded_schema
    assert '"default"' not in encoded_schema

    with pytest.raises(ValidationError):
        DiscoveryDecisionEnvelope.model_validate(
            {
                "decision": {
                    "action": "fill",
                    "reason": "Missing the required target and value.",
                }
            }
        )


@pytest.mark.asyncio
async def test_provider_error_preserves_safe_diagnostics_and_redacts_secrets(
) -> None:
    provider = OpenAIResponsesClient(
        OpenAIClientConfig(
            api_key=SecretStr("sk-config-secret-value"),
            model="gpt-5.6-terra",
        ),
        client=FailingOpenAIClient(),
    )
    observation = await RecordingSurface().observe()
    request = DiscoveryDecisionRequest(
        goal=goal(),
        step=1,
        application_origin="http://127.0.0.1:8000",
        observation={
            "url": observation.url,
            "title": observation.title,
            "visible_text": observation.visible_text,
            "controls": observation.controls,
            "dialogs": observation.dialogs,
            "headings": observation.headings,
        },
    )

    with pytest.raises(ModelProviderError) as caught:
        await provider.decide(request)

    details = caught.value.details
    assert details is not None
    assert details.status_code == 400
    assert details.error_class == "ProviderBadRequestError"
    assert details.error_type == "invalid_request_error"
    assert details.error_code is None
    assert details.request == "responses.parse"
    assert details.model == "gpt-5.6-terra"
    assert "'oneOf' is not permitted" in details.message

    safe_error = str(caught.value)
    assert "status_code" in safe_error
    assert "ProviderBadRequestError" in safe_error
    assert "invalid_request_error" in safe_error
    assert "sk-config-secret-value" not in safe_error
    assert "sk-provider-secret-value" not in safe_error
    assert "provider-cookie-secret" not in safe_error
    assert "provider-environment-secret" not in safe_error
    assert "Authorization" not in safe_error
    assert "Cookie" not in safe_error
    assert "OPENAI_API_KEY" not in safe_error


def test_real_provider_requires_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(ModelConfigurationError):
        OpenAIClientConfig.from_environment()
