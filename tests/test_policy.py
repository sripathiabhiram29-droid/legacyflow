import ast
from collections.abc import Iterator
import json
from pathlib import Path
import socket
from threading import Thread
from time import monotonic, sleep

import pytest
import uvicorn

from app.main import app
from capability.serialization import load_capability_artifact
from policy.engine import PolicyEngine
from policy.models import (
    PolicyActionRequest,
    PolicyDecisionType,
    PolicyRiskClass,
    PolicySource,
)
from policy.redaction import REDACTED, redact_sensitive
from replay.executor import ReplayExecutor
from replay.models import ReplayExecutorConfig, ReplayInvocation
from replay.results import ReplayStatus
from scripts.demo_policy import build_risky_confirmation_demo
from surface.base import Surface
from surface.models import (
    LocatorStrategy,
    NavigationResult,
    ScreenshotResult,
    SurfaceObservation,
    TargetLocator,
)
from surface.playwright_surface import PlaywrightSurfaceConfig, PlaywrightWebSurface


PROJECT_ROOT = Path(__file__).resolve().parent.parent
CAPABILITY_PATH = (
    PROJECT_ROOT
    / "capabilities"
    / "legacycore.member.lookup_savings_balance.v1.json"
)


def policy_request(
    *,
    url: str = "http://127.0.0.1:8000/riverbank/",
    action: str = "read",
    risk: PolicyRiskClass = PolicyRiskClass.READ_ONLY,
    target: TargetLocator | None = None,
) -> PolicyActionRequest:
    return PolicyActionRequest(
        source=PolicySource.REPLAY,
        action=action,
        url=url,
        declared_risk=risk,
        step_id="policy-test",
        target=target,
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/riverbank/",
        "http://127.0.0.1:8000/metro/",
    ],
)
def test_allowed_legacyflow_origins_and_routes_pass(url: str) -> None:
    decision = PolicyEngine().evaluate(policy_request(url=url))

    assert decision.decision == PolicyDecisionType.ALLOW
    assert decision.rule_id == "READ_ONLY_ALLOWED"


def test_external_origin_is_blocked() -> None:
    decision = PolicyEngine().evaluate(
        policy_request(url="https://example.com/riverbank/", action="navigate")
    )

    assert decision.decision == PolicyDecisionType.BLOCK
    assert decision.rule_id == "ORIGIN_NOT_ALLOWED"


def test_non_allowlisted_route_is_blocked() -> None:
    decision = PolicyEngine().evaluate(
        policy_request(url="http://127.0.0.1:8000/admin", action="navigate")
    )

    assert decision.decision == PolicyDecisionType.BLOCK
    assert decision.rule_id == "ROUTE_NOT_ALLOWED"


def test_read_only_action_is_allowed() -> None:
    decision = PolicyEngine().evaluate(policy_request(action="fill"))

    assert decision.decision == PolicyDecisionType.ALLOW
    assert decision.risk == PolicyRiskClass.READ_ONLY


def test_reversible_write_requires_confirmation() -> None:
    decision = PolicyEngine().evaluate(
        policy_request(
            action="click",
            risk=PolicyRiskClass.REVERSIBLE_WRITE,
            target=TargetLocator(
                strategy=LocatorStrategy.ROLE,
                role="button",
                value="Submit Address Change",
            ),
        )
    )

    assert decision.decision == PolicyDecisionType.REQUIRE_CONFIRMATION
    assert decision.risk == PolicyRiskClass.REVERSIBLE_WRITE
    assert decision.rule_id == "REVERSIBLE_WRITE_CONFIRMATION_REQUIRED"


def test_irreversible_target_cannot_hide_behind_read_only_metadata() -> None:
    decision = PolicyEngine().evaluate(
        policy_request(
            action="click",
            risk=PolicyRiskClass.READ_ONLY,
            target=TargetLocator(
                strategy=LocatorStrategy.ROLE,
                role="button",
                value="Confirm Account Closure",
            ),
        )
    )

    assert decision.decision == PolicyDecisionType.REQUIRE_CONFIRMATION
    assert decision.risk == PolicyRiskClass.IRREVERSIBLE
    assert decision.rule_id == "IRREVERSIBLE_CONFIRMATION_REQUIRED"


@pytest.mark.parametrize(
    "key",
    [
        "api_key",
        "Authorization",
        "cookie",
        "set-cookie",
        "token",
        "access_token",
        "refresh_token",
        "password",
        "secret",
    ],
)
def test_sensitive_fields_are_redacted(key: str) -> None:
    safe = redact_sensitive({key: "sensitive-value", "status": "readable"})

    assert safe[key] == REDACTED
    assert safe["status"] == "readable"
    assert "sensitive-value" not in json.dumps(safe)


def test_sensitive_fill_value_is_redacted_from_discovery_evidence_shape() -> None:
    safe = redact_sensitive(
        {
            "action": "fill",
            "target": {"strategy": "label", "value": "Password:"},
            "value": "do-not-persist",
        }
    )

    assert safe["value"] == REDACTED


class NeverStartedSurface(Surface):
    def __init__(self) -> None:
        self.started = False
        self.navigation_requests: list[str] = []

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.started = False

    async def navigate(self, url: str) -> NavigationResult:
        self.navigation_requests.append(url)
        return NavigationResult(url=url, title="Blocked")

    async def observe(self):
        return SurfaceObservation(url="about:blank", title="", visible_text="")

    async def click(self, target):
        raise AssertionError("blocked action reached Surface.click")

    async def fill(self, target, value):
        raise AssertionError("blocked action reached Surface.fill")

    async def read(self, target):
        raise AssertionError("blocked action reached Surface.read")

    async def wait_for(self, target):
        raise AssertionError("blocked action reached Surface.wait_for")

    async def screenshot(self, path: str | Path) -> ScreenshotResult:
        raise AssertionError("blocked invocation should not take a screenshot")

    async def current_url(self) -> str:
        return "about:blank"

    async def page_title(self) -> str:
        return ""


@pytest.mark.asyncio
async def test_external_navigation_is_blocked_before_surface_start(
    tmp_path: Path,
) -> None:
    capability = load_capability_artifact(CAPABILITY_PATH)
    surface = NeverStartedSurface()
    executor = ReplayExecutor(
        surface=surface,
        config=ReplayExecutorConfig(
            evidence_path=tmp_path / "external.jsonl",
            final_screenshot_path=tmp_path / "external.png",
        ),
    )
    result = await executor.run(
        capability,
        ReplayInvocation(
            capability_path=CAPABILITY_PATH,
            parameters={"member_id": "10002"},
            target_url="https://example.com/riverbank/",
        ),
    )
    evidence = [json.loads(line) for line in executor.evidence.path.read_text().splitlines()]

    assert result.status == ReplayStatus.FAILURE
    assert result.failure is not None
    assert result.failure.failure_type == "PolicyBlockedError"
    assert result.policy_decision is not None
    assert result.policy_decision.rule_id == "ORIGIN_NOT_ALLOWED"
    assert surface.started is False
    assert surface.navigation_requests == []
    assert evidence[0]["event"] == "policy_decision"
    assert evidence[0]["decision"] == "block"


@pytest.fixture(scope="session")
def policy_server_url() -> Iterator[str]:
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
        pytest.fail("Local policy test server did not start")

    yield f"http://127.0.0.1:{port}"

    server.should_exit = True
    thread.join(timeout=5)
    listener.close()
    assert not thread.is_alive(), "Local policy test server did not stop"


async def run_real_policy_replay(
    *,
    capability,
    target: str,
    tmp_path: Path,
):
    surface = PlaywrightWebSurface(
        PlaywrightSurfaceConfig(
            headless=True,
            action_timeout_ms=1_500,
            navigation_timeout_ms=6_000,
        )
    )
    executor = ReplayExecutor(
        surface=surface,
        config=ReplayExecutorConfig(
            evidence_path=tmp_path / "policy.jsonl",
            final_screenshot_path=tmp_path / "policy.png",
            overall_timeout_seconds=15,
        ),
    )
    result = await executor.run(
        capability,
        ReplayInvocation(
            capability_path=CAPABILITY_PATH,
            parameters={"member_id": "10002"},
            target_url=target,
        ),
    )
    assert surface.is_started is False
    return result, executor


@pytest.mark.asyncio
async def test_normal_replay_policy_checks_every_step_and_still_succeeds(
    policy_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    capability = load_capability_artifact(CAPABILITY_PATH)
    before = CAPABILITY_PATH.read_bytes()
    result, executor = await run_real_policy_replay(
        capability=capability,
        target=f"{policy_server_url}/riverbank/?scenario=normal",
        tmp_path=tmp_path,
    )
    evidence = [json.loads(line) for line in executor.evidence.path.read_text().splitlines()]
    policies = [record for record in evidence if record["event"] == "policy_decision"]

    assert result.status == ReplayStatus.SUCCESS
    assert result.outputs == {"savings_balance": "$8,421.10"}
    assert result.llm_calls == 0
    assert len(policies) == 7
    assert all(record["decision"] == "allow" for record in policies)
    assert {record.get("step_id") for record in policies} >= {
        "click-member-search",
        "fill-member-id",
        "click-search-member",
        "click-view-accounts",
    }
    assert CAPABILITY_PATH.read_bytes() == before


@pytest.mark.asyncio
async def test_risky_confirmation_requires_policy_confirmation_and_never_executes(
    policy_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    original = load_capability_artifact(CAPABILITY_PATH)
    risky = build_risky_confirmation_demo(original)
    result, executor = await run_real_policy_replay(
        capability=risky,
        target=f"{policy_server_url}/riverbank/?scenario=risky_confirmation",
        tmp_path=tmp_path,
    )
    evidence = [json.loads(line) for line in executor.evidence.path.read_text().splitlines()]
    confirmation = next(
        record
        for record in evidence
        if record.get("step_id") == "confirm-account-closure"
    )

    assert result.status == ReplayStatus.ESCALATION_REQUIRED
    assert result.escalation is not None
    assert result.escalation.reason.value == "policy_confirmation_required"
    assert result.policy_decision is not None
    assert result.policy_decision.risk == PolicyRiskClass.IRREVERSIBLE
    assert result.policy_decision.decision == PolicyDecisionType.REQUIRE_CONFIRMATION
    assert result.steps_executed == 6
    assert confirmation["event"] == "policy_decision"
    assert confirmation["decision"] == "require_confirmation"
    assert not any(
        record.get("event") == "step"
        and record.get("step_id") == "confirm-account-closure"
        for record in evidence
    )
    assert Path(result.screenshot_path or "").stat().st_size > 0


def test_policy_package_is_deterministic_and_has_no_model_dependency() -> None:
    imported_modules: set[str] = set()
    for path in sorted((PROJECT_ROOT / "policy").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_modules.add(node.module)

    assert "openai" not in imported_modules
    assert "discovery.llm" not in imported_modules
    assert "OPENAI_API_KEY" not in "".join(
        path.read_text(encoding="utf-8")
        for path in sorted((PROJECT_ROOT / "policy").glob("*.py"))
    )
