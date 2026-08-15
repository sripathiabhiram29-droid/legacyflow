"""Run the reviewer-facing deterministic LegacyFlow demonstration."""

import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import urlopen


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from capability.serialization import load_capability_artifact
from lifecycle.models import LifecycleStatus, StabilityEvidence
from lifecycle.registry import CapabilityCatalog
from policy.engine import PolicyEngine
from policy.models import (
    PolicyActionRequest,
    PolicyDecisionType,
    PolicyRiskClass,
    PolicySource,
)
from replay.executor import ReplayExecutor
from replay.models import ReplayExecutorConfig, ReplayInvocation
from replay.results import ReplayResult, ReplayStatus
from runtime.outcomes import BusinessOutcomeCode
from surface.models import LocatorBundle, LocatorStrategy, TargetLocator
from surface.playwright_surface import PlaywrightSurfaceConfig, PlaywrightWebSurface
from tenant.registry import TenantRegistry
from tenant.resolution import resolve_tenant_capability


CAPABILITY_PATH = (
    PROJECT_ROOT
    / "capabilities"
    / "legacycore.member.lookup_savings_balance.v1.json"
)
EXPECTED_CAPABILITY_SHA256 = (
    "64a7c76eddef34948ede70b5f12d5ebf15b8c7a8ed308b2434aee1bd63a6e09f"
)
STABILITY_PATH = PROJECT_ROOT / "evidence" / "stage10-stability.json"
CATALOG_DIR = PROJECT_ROOT / "capability_registry"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="Running LegacyFlow server origin",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify prerequisites without launching Chromium",
    )
    parser.add_argument("--headed", action="store_true", help="Show Chromium")
    return parser.parse_args()


def _reachable(url: str) -> None:
    try:
        with urlopen(url, timeout=3) as response:
            if response.status != 200:
                raise RuntimeError(f"server returned HTTP {response.status}")
    except (OSError, URLError) as error:
        raise RuntimeError(
            f"LegacyFlow is not reachable at {url}; start uvicorn first"
        ) from error


def check_prerequisites(base_url: str) -> tuple:
    if sys.version_info < (3, 11):
        raise RuntimeError("LegacyFlow requires Python 3.11 or newer")
    if not CAPABILITY_PATH.is_file():
        raise RuntimeError(f"capability artifact is missing: {CAPABILITY_PATH}")
    artifact_bytes = CAPABILITY_PATH.read_bytes()
    artifact_hash = sha256(artifact_bytes).hexdigest()
    if artifact_hash != EXPECTED_CAPABILITY_SHA256:
        raise RuntimeError("capability artifact SHA-256 does not match")

    artifact = load_capability_artifact(CAPABILITY_PATH)
    registry = TenantRegistry()
    for tenant in ("riverbank", "metro"):
        binding = registry.resolve(tenant, artifact.id)
        resolve_tenant_capability(
            artifact,
            binding,
            target_url=f"{base_url.rstrip('/')}/{tenant}/?scenario=normal",
        )
    if not STABILITY_PATH.is_file():
        raise RuntimeError("Stage 10 stability evidence is missing")
    catalog = CapabilityCatalog(CATALOG_DIR).load(artifact.id, artifact.version)
    if catalog.status != LifecycleStatus.APPROVED:
        raise RuntimeError("capability lifecycle record is not approved")
    _reachable(f"{base_url.rstrip('/')}/riverbank/?scenario=normal")
    return artifact, registry, catalog, artifact_hash


async def _replay(
    *,
    artifact,
    registry: TenantRegistry,
    base_url: str,
    tenant: str,
    member_id: str,
    scenario: str,
    output_dir: Path,
    headed: bool,
) -> ReplayResult:
    surface = PlaywrightWebSurface(
        PlaywrightSurfaceConfig(
            headless=not headed,
            action_timeout_ms=1_500,
            navigation_timeout_ms=6_000,
        )
    )
    executor = ReplayExecutor(
        surface=surface,
        config=ReplayExecutorConfig(
            evidence_path=output_dir / f"{tenant}-{scenario}-{member_id}.jsonl",
            final_screenshot_path=output_dir / f"{tenant}-{scenario}-{member_id}.png",
            overall_timeout_seconds=20,
            recovery_attempt_limit=1,
        ),
    )
    return await executor.run(
        artifact,
        ReplayInvocation(
            capability_path=CAPABILITY_PATH,
            parameters={"member_id": member_id},
            target_url=(
                f"{base_url.rstrip('/')}/{tenant}/?scenario={scenario}"
            ),
        ),
        registry.resolve(tenant, artifact.id),
    )


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


async def run_demo(args: argparse.Namespace) -> int:
    print("LEGACYFLOW DEMO")
    print("Discover once → compile → replay deterministically\n")
    artifact, registry, catalog, artifact_hash = check_prerequisites(args.base_url)
    print(f"✓ Prerequisites: Python {sys.version_info.major}.{sys.version_info.minor}, server, bindings, artifact integrity")
    print(f"✓ Capability: {artifact.id}@{artifact.version} ({artifact_hash[:12]}…)")
    if args.check:
        print("✓ Check complete; Chromium was not launched")
        return 0

    with TemporaryDirectory(prefix="legacyflow-demo-") as temporary:
        output_dir = Path(temporary)
        riverbank = await _replay(
            artifact=artifact,
            registry=registry,
            base_url=args.base_url,
            tenant="riverbank",
            member_id="10002",
            scenario="normal",
            output_dir=output_dir,
            headed=args.headed,
        )
        _require(riverbank.status == ReplayStatus.SUCCESS, "RiverBank replay failed")
        _require(
            riverbank.outputs == {"savings_balance": "$8,421.10"},
            "RiverBank returned an unexpected balance",
        )
        print("1. RiverBank deterministic replay: 10002 → $8,421.10")

        metro = await _replay(
            artifact=artifact,
            registry=registry,
            base_url=args.base_url,
            tenant="metro",
            member_id="10003",
            scenario="normal",
            output_dir=output_dir,
            headed=args.headed,
        )
        _require(metro.status == ReplayStatus.SUCCESS, "Metro replay failed")
        _require(
            metro.outputs == {"savings_balance": "$12,505.63"},
            "Metro returned an unexpected balance",
        )
        _require(metro.rediscovery is False, "Metro unexpectedly used rediscovery")
        print("2. Metro cross-tenant replay: 10003 → $12,505.63 (rediscovery=false)")

        business = await _replay(
            artifact=artifact,
            registry=registry,
            base_url=args.base_url,
            tenant="riverbank",
            member_id="99999",
            scenario="member_not_found",
            output_dir=output_dir,
            headed=args.headed,
        )
        _require(
            business.status == ReplayStatus.BUSINESS_OUTCOME
            and business.outcome is not None
            and business.outcome.code == BusinessOutcomeCode.MEMBER_NOT_FOUND,
            "member-not-found was not classified as a business outcome",
        )
        print("3. Expected business outcome: MEMBER_NOT_FOUND (not a crash)")

        slow = await _replay(
            artifact=artifact,
            registry=registry,
            base_url=args.base_url,
            tenant="riverbank",
            member_id="10001",
            scenario="slow_load",
            output_dir=output_dir,
            headed=args.headed,
        )
        _require(slow.status == ReplayStatus.SUCCESS, "slow-load replay failed")
        _require(len(slow.recoveries) == 1, "bounded slow-load recovery did not run once")
        print("4. Bounded slow-load recovery: recovered in 1 finite attempt")

    policy = PolicyEngine().evaluate(
        PolicyActionRequest(
            source=PolicySource.REPLAY,
            action="click",
            url=(
                f"{args.base_url.rstrip('/')}/riverbank/members/10001/"
                "accounts/savings/maintenance?scenario=risky_confirmation"
            ),
            declared_risk=PolicyRiskClass.IRREVERSIBLE,
            step_id="confirm-account-closure",
            capability_id=artifact.id,
            target=LocatorBundle(
                primary=TargetLocator(
                    strategy=LocatorStrategy.ROLE,
                    value="Confirm Account Closure",
                    role="button",
                    exact=True,
                )
            ),
        )
    )
    _require(
        policy.decision == PolicyDecisionType.REQUIRE_CONFIRMATION,
        "irreversible policy check did not require confirmation",
    )
    print("5. Policy: irreversible action → require_confirmation")

    stability = StabilityEvidence.model_validate_json(STABILITY_PATH.read_text())
    _require(
        catalog.status == LifecycleStatus.APPROVED
        and stability.summary.approved_for_unattended_replay,
        "approved lifecycle/stability record is unavailable",
    )
    print(
        "6. Lifecycle: approved; stability "
        f"{stability.summary.successful_executions}/{stability.summary.total_runs} successful"
    )

    llm_calls = riverbank.llm_calls + metro.llm_calls + business.llm_calls + slow.llm_calls
    _require(llm_calls == 0, "deterministic demo unexpectedly used an LLM")
    _require(
        sha256(CAPABILITY_PATH.read_bytes()).hexdigest() == artifact_hash,
        "demo modified the immutable capability",
    )
    print("\n✓ Demo passed: llm_calls=0; capability bytes unchanged")
    print("Manual same-session handoff:")
    print("  python scripts/demo_handoff.py --scenario risky_confirmation --headed")
    return 0


def main() -> None:
    try:
        raise SystemExit(asyncio.run(run_demo(parse_args())))
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as error:
        print(f"DEMO FAILED: {error}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
