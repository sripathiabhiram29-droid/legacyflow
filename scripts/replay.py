"""Replay a saved LegacyFlow capability without any model dependency."""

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
from tenant.errors import TenantBindingNotFound
from tenant.registry import TenantRegistry


def _parameters(values: list[str]) -> dict[str, str]:
    parameters: dict[str, str] = {}
    for value in values:
        name, separator, parameter_value = value.partition("=")
        if not separator or not name.strip():
            raise ValueError("--param must use NAME=VALUE")
        name = name.strip()
        if name in parameters:
            raise ValueError(f"duplicate parameter: {name}")
        parameters[name] = parameter_value
    return parameters


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capability", required=True, help="Capability JSON path")
    parser.add_argument("--target", required=True, help="Starting application URL")
    parser.add_argument(
        "--tenant",
        choices=("riverbank", "metro"),
        help="Resolve a typed tenant binding before deterministic replay",
    )
    parser.add_argument(
        "--param",
        action="append",
        default=[],
        help="Typed capability input as NAME=VALUE (repeatable)",
    )
    parser.add_argument("--headed", action="store_true", help="Show Chromium")
    parser.add_argument("--timeout-seconds", type=float, default=60.0)
    parser.add_argument(
        "--action-timeout-ms",
        type=int,
        default=1_500,
        help="Finite timeout for each Surface action",
    )
    parser.add_argument(
        "--recovery-attempts",
        type=int,
        default=1,
        help="Bounded slow-condition recovery attempts (0-3)",
    )
    parser.add_argument(
        "--evidence",
        default=str(PROJECT_ROOT / "evidence" / "stage5-replay.jsonl"),
        help="JSONL execution-evidence path",
    )
    parser.add_argument(
        "--screenshot",
        default=str(PROJECT_ROOT / "evidence" / "stage5-replay-final.png"),
        help="Final or failure screenshot path",
    )
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    capability_path = Path(args.capability).expanduser().resolve()
    try:
        parameters = _parameters(args.param)
        capability = load_capability_artifact(capability_path)
        tenant_binding = (
            TenantRegistry().resolve(args.tenant, capability.id)
            if args.tenant is not None
            else None
        )
        invocation = ReplayInvocation(
            capability_path=capability_path,
            parameters=parameters,
            target_url=args.target,
        )
        config = ReplayExecutorConfig(
            evidence_path=Path(args.evidence),
            final_screenshot_path=Path(args.screenshot),
            overall_timeout_seconds=args.timeout_seconds,
            recovery_attempt_limit=args.recovery_attempts,
        )
    except (OSError, ValueError, TenantBindingNotFound) as error:
        print(f"Replay configuration error: {error}", file=sys.stderr)
        return 2

    executor = ReplayExecutor(
        surface=PlaywrightWebSurface(
            PlaywrightSurfaceConfig(
                headless=not args.headed,
                action_timeout_ms=args.action_timeout_ms,
            )
        ),
        config=config,
    )
    result = await executor.run(capability, invocation, tenant_binding)
    print(json.dumps(result.model_dump(mode="json"), indent=2))
    return (
        0
        if result.status
        in {ReplayStatus.SUCCESS, ReplayStatus.BUSINESS_OUTCOME}
        else 1
    )


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
