"""Generate structured evidence for a deterministic tenant variant mismatch."""

import argparse
import asyncio
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from capability.serialization import load_capability_artifact
from replay.executor import ReplayExecutor
from replay.models import ReplayExecutorConfig, ReplayInvocation
from replay.results import ReplayStatus
from surface.playwright_surface import PlaywrightSurfaceConfig, PlaywrightWebSurface
from tenant.registry import TenantRegistry


DEFAULT_CAPABILITY = (
    PROJECT_ROOT
    / "capabilities"
    / "legacycore.member.lookup_savings_balance.v1.json"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capability", default=str(DEFAULT_CAPABILITY))
    parser.add_argument(
        "--target",
        default="http://127.0.0.1:8000/metro/?scenario=normal",
    )
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    source = Path(args.capability).expanduser().resolve()
    capability = load_capability_artifact(source)
    valid = TenantRegistry().resolve("metro", capability.id)
    mismatched = valid.model_copy(update={"version_hint": "8.0"})
    executor = ReplayExecutor(
        surface=PlaywrightWebSurface(PlaywrightSurfaceConfig(headless=True)),
        config=ReplayExecutorConfig(
            evidence_path=(
                PROJECT_ROOT
                / "evidence"
                / "stage9-metro-variant-mismatch.jsonl"
            ),
            final_screenshot_path=(
                PROJECT_ROOT / "evidence" / "stage9-metro-variant-mismatch.png"
            ),
        ),
    )
    result = await executor.run(
        capability,
        ReplayInvocation(
            capability_path=source,
            parameters={"member_id": "10002"},
            target_url=args.target,
        ),
        mismatched,
    )
    print(json.dumps(result.model_dump(mode="json"), indent=2))
    return (
        0
        if result.status == ReplayStatus.FAILURE
        and result.failure is not None
        and result.failure.failure_type == "TenantVariantMismatch"
        else 1
    )


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
