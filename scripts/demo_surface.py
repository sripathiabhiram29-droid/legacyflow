"""Operate both LegacyCore tenants only through the generic surface contract."""

import argparse
import asyncio
import json
from pathlib import Path
import sys
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from surface.base import Surface
from surface.models import LocatorBundle, LocatorStrategy, TargetLocator
from surface.playwright_surface import PlaywrightSurfaceConfig, PlaywrightWebSurface


TENANT_ACTIONS = {
    "riverbank": {
        "services": "Open Member Services",
        "identifier": "Member ID:",
        "search": "Search Member",
        "accounts": "View Accounts",
        "savings": "Open Savings Account",
    },
    "metro": {
        "services": "Open Customer Services",
        "identifier": "Customer Number:",
        "search": "Find Customer",
        "accounts": "View Deposit Accounts",
        "savings": "Open Share Savings",
    },
}


def role_target(role: str, name: str) -> TargetLocator:
    return TargetLocator(
        strategy=LocatorStrategy.ROLE,
        role=role,
        value=name,
    )


async def operate_tenant(
    surface: Surface,
    *,
    base_url: str,
    tenant: str,
) -> dict[str, Any]:
    actions = TENANT_ACTIONS[tenant]
    evidence: dict[str, Any] = {}

    await surface.navigate(f"{base_url}/{tenant}/?scenario=normal")
    result = await surface.click(role_target("link", actions["services"]))
    evidence["open_services"] = result.resolution.model_dump(mode="json")

    identifier = LocatorBundle(
        primary=role_target("textbox", "Unavailable semantic name"),
        fallbacks=(
            TargetLocator(
                strategy=LocatorStrategy.LABEL,
                value=actions["identifier"],
            ),
        ),
    )
    result = await surface.fill(identifier, "10001")
    evidence["fill_identifier"] = result.resolution.model_dump(mode="json")

    result = await surface.click(role_target("button", actions["search"]))
    evidence["submit_search"] = result.resolution.model_dump(mode="json")
    result = await surface.click(role_target("link", actions["accounts"]))
    evidence["open_accounts"] = result.resolution.model_dump(mode="json")
    result = await surface.click(role_target("link", actions["savings"]))
    evidence["open_savings"] = result.resolution.model_dump(mode="json")

    balance_result = await surface.read(
        TargetLocator(
            strategy=LocatorStrategy.CSS,
            value='[data-field="savings-balance"]',
        )
    )
    evidence["read_balance"] = balance_result.resolution.model_dump(mode="json")
    screenshot_result = await surface.screenshot(
        PROJECT_ROOT / "evidence" / f"stage2-{tenant}-savings.png"
    )

    return {
        "tenant": tenant,
        "member_id": "10001",
        "balance": balance_result.text,
        "status": "surface_demo_complete",
        "screenshot": screenshot_result.path,
        "locator_evidence": evidence,
    }


async def run_demo(base_url: str, headed: bool | None) -> list[dict[str, Any]]:
    config = (
        PlaywrightSurfaceConfig()
        if headed is None
        else PlaywrightSurfaceConfig(headless=not headed)
    )
    surface = PlaywrightWebSurface(config)
    results: list[dict[str, Any]] = []
    await surface.start()
    try:
        for tenant in ("riverbank", "metro"):
            results.append(
                await operate_tenant(
                    surface,
                    base_url=base_url.rstrip("/"),
                    tenant=tenant,
                )
            )
    finally:
        await surface.stop()
    return results


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="Running LegacyFlow application URL",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--headed", action="store_true", help="Show Chromium")
    mode.add_argument("--headless", action="store_true", help="Hide Chromium")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    headed = True if args.headed else False if args.headless else None
    results = asyncio.run(run_demo(args.base_url, headed))
    for result in results:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
