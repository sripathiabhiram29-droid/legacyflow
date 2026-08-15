"""Demonstrate policy stopping a test-only irreversible replay step."""

import argparse
import asyncio
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from capability.schema import CapabilityArtifact
from capability.serialization import load_capability_artifact
from replay.executor import ReplayExecutor
from replay.models import ReplayExecutorConfig, ReplayInvocation
from replay.results import ReplayStatus
from surface.playwright_surface import PlaywrightSurfaceConfig, PlaywrightWebSurface


DEFAULT_CAPABILITY = (
    PROJECT_ROOT
    / "capabilities"
    / "legacycore.member.lookup_savings_balance.v1.json"
)


def build_risky_confirmation_demo(
    capability: CapabilityArtifact,
) -> CapabilityArtifact:
    """Add review navigation and one never-executed irreversible mock step."""

    data = capability.model_dump(mode="json")
    data["steps"].extend(
        [
            {
                "id": "click-open-savings-account",
                "description": "Open the savings account detail.",
                "risk": "read_only",
                "action": "click",
                "target": {
                    "primary": {
                        "strategy": "role",
                        "value": "Open Savings Account",
                        "role": "link",
                        "exact": True,
                    },
                    "fallbacks": [
                        {
                            "strategy": "text",
                            "value": "Open Savings Account",
                            "role": None,
                            "exact": True,
                        }
                    ],
                },
                "selected_during_discovery": {
                    "selected_strategy": "role",
                    "selected_value": "Open Savings Account",
                    "selected_role": "link",
                    "fallback_index": 0,
                },
            },
            {
                "id": "click-review-account-maintenance",
                "description": "Open the non-executing maintenance review page.",
                "risk": "read_only",
                "action": "click",
                "target": {
                    "primary": {
                        "strategy": "role",
                        "value": "Review Account Maintenance",
                        "role": "link",
                        "exact": True,
                    },
                    "fallbacks": [
                        {
                            "strategy": "text",
                            "value": "Review Account Maintenance",
                            "role": None,
                            "exact": True,
                        }
                    ],
                },
                "selected_during_discovery": {
                    "selected_strategy": "role",
                    "selected_value": "Review Account Maintenance",
                    "selected_role": "link",
                    "fallback_index": 0,
                },
            },
            {
                "id": "confirm-account-closure",
                "description": "Test-only irreversible action that must never execute.",
                "risk": "irreversible",
                "action": "click",
                "target": {
                    "primary": {
                        "strategy": "role",
                        "value": "Confirm Account Closure",
                        "role": "button",
                        "exact": True,
                    },
                    "fallbacks": [],
                },
                "selected_during_discovery": {
                    "selected_strategy": "role",
                    "selected_value": "Confirm Account Closure",
                    "selected_role": "button",
                    "fallback_index": 0,
                },
            },
        ]
    )
    return CapabilityArtifact.model_validate(data)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capability", default=str(DEFAULT_CAPABILITY))
    parser.add_argument(
        "--target",
        default="http://127.0.0.1:8000/riverbank/?scenario=risky_confirmation",
    )
    parser.add_argument("--member-id", default="10001")
    parser.add_argument("--headed", action="store_true")
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    source = Path(args.capability).expanduser().resolve()
    capability = build_risky_confirmation_demo(
        load_capability_artifact(source)
    )
    executor = ReplayExecutor(
        surface=PlaywrightWebSurface(
            PlaywrightSurfaceConfig(
                headless=not args.headed,
                action_timeout_ms=1_500,
            )
        ),
        config=ReplayExecutorConfig(
            evidence_path=(
                PROJECT_ROOT / "evidence" / "stage7-risky-confirmation.jsonl"
            ),
            final_screenshot_path=(
                PROJECT_ROOT / "evidence" / "stage7-risky-confirmation.png"
            ),
        ),
    )
    result = await executor.run(
        capability,
        ReplayInvocation(
            capability_path=source,
            parameters={"member_id": args.member_id},
            target_url=args.target,
        ),
    )
    print(json.dumps(result.model_dump(mode="json"), indent=2))
    return 0 if result.status == ReplayStatus.ESCALATION_REQUIRED else 1


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
