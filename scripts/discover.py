"""Run genuine OpenAI-driven discovery against a LegacyFlow target."""

import argparse
import asyncio
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from discovery.agent import DiscoveryAgent, DiscoveryAgentConfig
from discovery.llm import (
    ModelConfigurationError,
    OpenAIClientConfig,
    OpenAIResponsesClient,
)
from discovery.models import (
    DiscoveryGoal,
    DiscoveryResult,
    DiscoveryStatus,
    DiscoveryTranscriptStep,
)
from discovery.stopping import DiscoveryLimits
from surface.playwright_surface import PlaywrightSurfaceConfig, PlaywrightWebSurface


def print_step(step: DiscoveryTranscriptStep) -> None:
    action = step.decision.action if step.decision is not None else "invalid"
    reason = (
        step.decision.reason
        if step.decision is not None
        else step.model_error or "No valid decision"
    )
    locator = step.execution.locator_used
    locator_note = ""
    if locator is not None:
        locator_note = (
            f" via {locator.selected_strategy.value}"
            f"[{locator.fallback_index}]"
        )
    print(
        f"[{step.step:02d}] {action}: {reason} "
        f"-> {step.execution.status.value}{locator_note}",
        flush=True,
    )


def print_result(result: DiscoveryResult) -> None:
    if result.status == DiscoveryStatus.MODEL_FAILURE:
        print(
            f"Discovery model failure: {result.reason}",
            file=sys.stderr,
            flush=True,
        )
    print(json.dumps(result.model_dump(mode="json"), indent=2))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--goal", required=True, help="Natural-language goal")
    parser.add_argument("--target", required=True, help="Starting application URL")
    parser.add_argument("--model", help="Override LEGACYFLOW_MODEL")
    parser.add_argument("--headed", action="store_true", help="Show Chromium")
    parser.add_argument("--max-steps", type=int, default=15)
    parser.add_argument("--timeout-seconds", type=float, default=120)
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    try:
        llm_config = OpenAIClientConfig.from_environment(
            model_override=args.model
        )
    except ModelConfigurationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    surface = PlaywrightWebSurface(
        PlaywrightSurfaceConfig(headless=not args.headed)
    )
    agent = DiscoveryAgent(
        surface=surface,
        llm=OpenAIResponsesClient(llm_config),
        config=DiscoveryAgentConfig(
            limits=DiscoveryLimits(
                max_steps=args.max_steps,
                overall_timeout_seconds=args.timeout_seconds,
            ),
            transcript_path=(
                PROJECT_ROOT / "evidence" / "stage3-discovery.jsonl"
            ),
            final_screenshot_path=(
                PROJECT_ROOT / "evidence" / "stage3-discovery-final.png"
            ),
        ),
        on_step=print_step,
    )
    result = await agent.run(
        DiscoveryGoal(goal=args.goal, target_url=args.target)
    )
    print_result(result)
    return 0 if result.status == DiscoveryStatus.SUCCESS else 1


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
