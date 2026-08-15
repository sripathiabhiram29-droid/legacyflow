"""Run a headed same-session human handoff demonstration."""

import argparse
import asyncio
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from capability.serialization import load_capability_artifact
from escalation.controller import HandoffController
from escalation.models import OperatorDecision
from escalation.operator import InteractiveTerminalOperator, ScriptedOperator
from escalation.session import HumanOwnedSurface
from replay.executor import ReplayExecutor
from replay.models import ReplayExecutorConfig, ReplayInvocation
from replay.results import ReplayStatus
from scripts.demo_policy import build_risky_confirmation_demo
from surface.models import LocatorBundle, LocatorStrategy, TargetLocator
from surface.playwright_surface import PlaywrightSurfaceConfig, PlaywrightWebSurface


DEFAULT_CAPABILITY = (
    PROJECT_ROOT
    / "capabilities"
    / "legacycore.member.lookup_savings_balance.v1.json"
)


def _button(name: str) -> LocatorBundle:
    return LocatorBundle(
        primary=TargetLocator(
            strategy=LocatorStrategy.ROLE,
            value=name,
            role="button",
            exact=True,
        )
    )


def _link(name: str) -> LocatorBundle:
    return LocatorBundle(
        primary=TargetLocator(
            strategy=LocatorStrategy.ROLE,
            value=name,
            role="link",
            exact=True,
        )
    )


async def _scripted_risky(surface: HumanOwnedSurface) -> None:
    await surface.click(_button("Confirm Account Closure"))


async def _scripted_dialog(surface: HumanOwnedSurface) -> None:
    await surface.click(_button("Acknowledge"))


async def _scripted_session(surface: HumanOwnedSurface) -> None:
    await surface.click(_link("Return to Start"))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capability", default=str(DEFAULT_CAPABILITY))
    parser.add_argument(
        "--target",
        default=None,
    )
    parser.add_argument("--member-id", default="10001")
    parser.add_argument(
        "--scenario",
        choices=("risky_confirmation", "unexpected_dialog", "session_expired"),
        default="risky_confirmation",
    )
    parser.add_argument(
        "--scripted",
        action="store_true",
        help="Use the deterministic test operator instead of terminal input.",
    )
    parser.add_argument(
        "--abort",
        action="store_true",
        help="With --scripted, choose abort without performing a human action.",
    )
    parser.add_argument(
        "--headed",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Run headed (the default and required for a real person).",
    )
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    source = Path(args.capability).expanduser().resolve()
    capability = load_capability_artifact(source)
    if args.scenario == "risky_confirmation":
        capability = build_risky_confirmation_demo(capability)
    target_url = args.target or (
        "http://127.0.0.1:8000/riverbank/"
        f"?scenario={args.scenario}"
    )

    if not args.headed and not args.scripted:
        raise ValueError("interactive human handoff requires headed Chromium")

    slug = {
        "risky_confirmation": "risky",
        "unexpected_dialog": "dialog",
        "session_expired": "session-expired",
    }[args.scenario]
    scripted_actions = {
        "risky_confirmation": _scripted_risky,
        "unexpected_dialog": _scripted_dialog,
        "session_expired": _scripted_session,
    }
    operator = (
        ScriptedOperator(
            decision=(
                OperatorDecision.ABORT if args.abort else OperatorDecision.RESUME
            ),
            action=None if args.abort else scripted_actions[args.scenario],
        )
        if args.scripted
        else InteractiveTerminalOperator()
    )
    surface = PlaywrightWebSurface(
        PlaywrightSurfaceConfig(
            headless=not args.headed,
            action_timeout_ms=2_000,
            navigation_timeout_ms=8_000,
        )
    )
    controller = HandoffController(surface=surface, operator=operator)
    executor = ReplayExecutor(
        surface=surface,
        handoff_controller=controller,
        config=ReplayExecutorConfig(
            evidence_path=(
                PROJECT_ROOT / "evidence" / f"stage8-{slug}-handoff.jsonl"
            ),
            final_screenshot_path=(
                PROJECT_ROOT / "evidence" / f"stage8-{slug}-final.png"
            ),
            handoff_before_screenshot_path=(
                PROJECT_ROOT / "evidence" / f"stage8-{slug}-before-handoff.png"
            ),
            handoff_after_screenshot_path=(
                PROJECT_ROOT / "evidence" / f"stage8-{slug}-after-handoff.png"
            ),
            overall_timeout_seconds=300,
        ),
    )
    result = await executor.run(
        capability,
        ReplayInvocation(
            capability_path=source,
            parameters={"member_id": args.member_id},
            target_url=target_url,
        ),
    )
    print(json.dumps(result.model_dump(mode="json"), indent=2))
    expected = (
        {ReplayStatus.SUCCESS}
        if args.scenario != "session_expired" and not args.abort
        else {ReplayStatus.ESCALATION_REQUIRED, ReplayStatus.FAILURE}
    )
    return 0 if result.status in expected else 1


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
