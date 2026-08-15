import ast
from collections.abc import Iterator
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
from threading import Thread
from time import monotonic, sleep

import pytest
import uvicorn

from app.main import app
from capability.serialization import load_capability_artifact
from replay.executor import ReplayExecutor
from replay.models import ReplayExecutorConfig, ReplayInvocation
from replay.results import ReplayStatus
from runtime.outcomes import BusinessOutcomeCode
from surface.playwright_surface import PlaywrightSurfaceConfig, PlaywrightWebSurface
from tenant.bindings import load_tenant_binding
from tenant.errors import TenantVariantMismatch
from tenant.models import LocatorValueOverride, TenantBinding
from tenant.registry import TenantRegistry
from tenant.resolution import resolve_tenant_capability


PROJECT_ROOT = Path(__file__).resolve().parent.parent
CAPABILITY_PATH = (
    PROJECT_ROOT
    / "capabilities"
    / "legacycore.member.lookup_savings_balance.v1.json"
)
ARTIFACT_SHA256 = (
    "64a7c76eddef34948ede70b5f12d5ebf15b8c7a8ed308b2434aee1bd63a6e09f"
)


def test_tenant_binding_schema_is_typed_and_forbids_unknown_fields() -> None:
    metro = load_tenant_binding(PROJECT_ROOT / "tenant" / "bindings" / "metro.json")

    assert isinstance(metro, TenantBinding)
    assert metro.tenant_id == "metro"
    assert len(metro.locator_overrides) == 4
    with pytest.raises(ValueError):
        TenantBinding.model_validate({**metro.model_dump(), "unknown": True})


def test_riverbank_registry_resolves_baseline_without_overrides() -> None:
    artifact = load_capability_artifact(CAPABILITY_PATH)
    binding = TenantRegistry().resolve("riverbank", artifact.id)

    assert binding.tenant_id == "riverbank"
    assert binding.locator_overrides == ()
    assert binding.extraction_overrides == ()


def test_metro_registry_resolves_same_base_capability() -> None:
    artifact = load_capability_artifact(CAPABILITY_PATH)
    binding = TenantRegistry().resolve("metro", artifact.id)

    assert binding.base_capability_id == artifact.id
    assert binding.base_capability_version == artifact.version
    assert binding.binding_version == "1.0.0"


def test_tenant_resolution_keeps_base_artifact_byte_and_model_immutable() -> None:
    before_bytes = CAPABILITY_PATH.read_bytes()
    artifact = load_capability_artifact(CAPABILITY_PATH)
    before_model = artifact.model_dump_json()
    resolve_tenant_capability(
        artifact,
        TenantRegistry().resolve("metro", artifact.id),
        target_url="http://127.0.0.1:8000/metro/?scenario=normal",
    )

    assert CAPABILITY_PATH.read_bytes() == before_bytes
    assert artifact.model_dump_json() == before_model
    assert sha256(before_bytes).hexdigest() == ARTIFACT_SHA256


def test_metro_locator_overrides_are_deterministic_and_field_scoped() -> None:
    artifact = load_capability_artifact(CAPABILITY_PATH)
    resolution = resolve_tenant_capability(
        artifact,
        TenantRegistry().resolve("metro", artifact.id),
    )
    steps = {step.id: step for step in resolution.resolved_capability.steps}

    assert steps["click-member-search"].target.primary.value == "Member Lookup"
    assert steps["fill-member-id"].target.primary.value == "Customer Number:"
    assert steps["click-search-member"].target.primary.value == "Find Customer"
    assert steps["click-view-accounts"].target.primary.value == "View Deposit Accounts"
    assert all(event.event == "tenant_override_applied" for event in resolution.events)


def test_metro_extraction_override_changes_only_shared_table_terms() -> None:
    artifact = load_capability_artifact(CAPABILITY_PATH)
    resolution = resolve_tenant_capability(
        artifact,
        TenantRegistry().resolve("metro", artifact.id),
    )
    extraction = resolution.resolved_capability.output_extractions[0]

    assert extraction.row_column == "Account Type"
    assert extraction.row_value == "Share Savings"
    assert extraction.value_column == "Available Balance"
    assert extraction.target.primary.value == ".account-table"


def test_incorrect_expected_locator_is_a_variant_mismatch() -> None:
    artifact = load_capability_artifact(CAPABILITY_PATH)
    binding = TenantRegistry().resolve("metro", artifact.id)
    bad_first = binding.locator_overrides[0].model_copy(
        update={"expected_base_value": "Incorrect Base Label"}
    )
    invalid = binding.model_copy(
        update={"locator_overrides": (bad_first, *binding.locator_overrides[1:])}
    )

    with pytest.raises(TenantVariantMismatch) as captured:
        resolve_tenant_capability(artifact, invalid)

    assert captured.value.tenant == "metro"
    assert captured.value.component == "step:click-member-search.target.primary.value"


def test_no_duplicate_complete_metro_capability_exists() -> None:
    artifacts = list((PROJECT_ROOT / "capabilities").glob("*.json"))

    assert artifacts == [CAPABILITY_PATH]
    assert not any("metro" in path.name.lower() for path in artifacts)


@pytest.fixture(scope="session")
def tenant_server_url() -> Iterator[str]:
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
        pytest.fail("Local tenant test server did not start")

    yield f"http://127.0.0.1:{port}"

    server.should_exit = True
    thread.join(timeout=5)
    listener.close()
    assert not thread.is_alive()


async def run_tenant_replay(
    *,
    tenant: str,
    member_id: str,
    base_url: str,
    tmp_path: Path,
    scenario: str = "normal",
):
    artifact = load_capability_artifact(CAPABILITY_PATH)
    binding = TenantRegistry().resolve(tenant, artifact.id)
    surface = PlaywrightWebSurface(
        PlaywrightSurfaceConfig(
            headless=True,
            action_timeout_ms=1_500,
            navigation_timeout_ms=6_000,
        )
    )
    runner = ReplayExecutor(
        surface=surface,
        config=ReplayExecutorConfig(
            evidence_path=tmp_path / f"{tenant}-{member_id}-{scenario}.jsonl",
            final_screenshot_path=tmp_path / f"{tenant}-{member_id}-{scenario}.png",
            overall_timeout_seconds=20,
        ),
    )
    result = await runner.run(
        artifact,
        ReplayInvocation(
            capability_path=CAPABILITY_PATH,
            parameters={"member_id": member_id},
            target_url=f"{base_url}/{tenant}/?scenario={scenario}",
        ),
        binding,
    )
    records = [
        json.loads(line)
        for line in Path(result.evidence_path).read_text().splitlines()
    ]
    return result, records, surface


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("member_id", "balance"),
    [("10002", "$8,421.10"), ("10003", "$12,505.63")],
)
async def test_metro_reuses_base_capability_for_multiple_members(
    tenant_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    member_id: str,
    balance: str,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result, records, surface = await run_tenant_replay(
        tenant="metro",
        member_id=member_id,
        base_url=tenant_server_url,
        tmp_path=tmp_path,
    )

    assert result.status == ReplayStatus.SUCCESS
    assert result.outputs == {"savings_balance": balance}
    assert result.tenant == "metro"
    assert result.binding_version == "1.0.0"
    assert result.rediscovery is False
    assert result.llm_calls == 0
    assert "OPENAI_API_KEY" not in os.environ
    assert any(record["event"] == "tenant_binding_resolved" for record in records)
    assert not any("discovery" in record["event"] for record in records)
    assert surface.is_started is False


@pytest.mark.asyncio
async def test_riverbank_binding_regression_returns_member_10002_balance(
    tenant_server_url: str,
    tmp_path: Path,
) -> None:
    result, records, _ = await run_tenant_replay(
        tenant="riverbank",
        member_id="10002",
        base_url=tenant_server_url,
        tmp_path=tmp_path,
    )

    assert result.status == ReplayStatus.SUCCESS
    assert result.outputs == {"savings_balance": "$8,421.10"}
    binding = next(record for record in records if record["event"] == "tenant_binding_resolved")
    assert binding["override_count"] == 0


@pytest.mark.asyncio
async def test_metro_evidence_contains_metadata_overrides_and_policy(
    tenant_server_url: str,
    tmp_path: Path,
) -> None:
    result, records, _ = await run_tenant_replay(
        tenant="metro",
        member_id="10002",
        base_url=tenant_server_url,
        tmp_path=tmp_path,
    )
    summary = records[-1]
    overrides = [record for record in records if record["event"] == "tenant_override_applied"]
    policies = [record for record in records if record["event"] == "policy_decision"]

    assert len(overrides) == 10
    assert any(record["field"] == "row_value" for record in overrides)
    assert summary["tenant"] == "metro"
    assert summary["base_capability_id"] == result.base_capability_id
    assert summary["binding_version"] == "1.0.0"
    assert summary["rediscovery"] is False
    assert policies and all(record["decision"] == "allow" for record in policies)


@pytest.mark.asyncio
async def test_metro_member_not_found_uses_existing_runtime_classifier(
    tenant_server_url: str,
    tmp_path: Path,
) -> None:
    result, records, _ = await run_tenant_replay(
        tenant="metro",
        member_id="99999",
        base_url=tenant_server_url,
        tmp_path=tmp_path,
        scenario="member_not_found",
    )

    assert result.status == ReplayStatus.BUSINESS_OUTCOME
    assert result.outcome is not None
    assert result.outcome.code == BusinessOutcomeCode.MEMBER_NOT_FOUND
    assert any(record["event"] == "runtime_state" for record in records)


@pytest.mark.asyncio
async def test_invalid_version_binding_returns_structured_mismatch_before_browser(
    tmp_path: Path,
) -> None:
    artifact = load_capability_artifact(CAPABILITY_PATH)
    binding = TenantRegistry().resolve("metro", artifact.id).model_copy(
        update={"version_hint": "8.0"}
    )
    surface = PlaywrightWebSurface(PlaywrightSurfaceConfig(headless=True))
    runner = ReplayExecutor(
        surface=surface,
        config=ReplayExecutorConfig(
            evidence_path=tmp_path / "mismatch.jsonl",
            final_screenshot_path=tmp_path / "mismatch.png",
        ),
    )
    result = await runner.run(
        artifact,
        ReplayInvocation(
            capability_path=CAPABILITY_PATH,
            parameters={"member_id": "10002"},
            target_url="http://127.0.0.1:8000/metro/?scenario=normal",
        ),
        binding,
    )
    records = [json.loads(line) for line in runner.evidence.path.read_text().splitlines()]

    assert result.status == ReplayStatus.FAILURE
    assert result.failure is not None
    assert result.failure.failure_type == "TenantVariantMismatch"
    assert result.failure.action == "tenant_resolution"
    assert result.tenant == "metro"
    assert records[0]["event"] == "tenant_variant_mismatch"
    assert surface.is_started is False


def test_tenant_and_replay_resolution_have_no_model_or_discovery_dependency() -> None:
    imports: set[str] = set()
    source = ""
    for directory in (PROJECT_ROOT / "tenant", PROJECT_ROOT / "lifecycle"):
        for path in directory.glob("*.py"):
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
