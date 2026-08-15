from collections.abc import AsyncIterator, Iterator
import socket
from threading import Thread
from time import monotonic, sleep

import pytest
import pytest_asyncio
import uvicorn

from app.config import settings
from app.main import app
from surface.errors import TargetNotFoundError
from surface.models import LocatorBundle, LocatorStrategy, TargetLocator
from surface.playwright_surface import PlaywrightSurfaceConfig, PlaywrightWebSurface


@pytest.fixture(scope="session")
def live_server_url() -> Iterator[str]:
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
        pytest.fail("Local LegacyFlow test server did not start")

    yield f"http://127.0.0.1:{port}"

    server.should_exit = True
    thread.join(timeout=5)
    listener.close()
    assert not thread.is_alive(), "Local LegacyFlow test server did not stop"


@pytest_asyncio.fixture
async def web_surface() -> AsyncIterator[PlaywrightWebSurface]:
    surface = PlaywrightWebSurface(
        PlaywrightSurfaceConfig(
            headless=True,
            action_timeout_ms=1_500,
            navigation_timeout_ms=6_000,
        )
    )
    await surface.start()
    try:
        yield surface
    finally:
        await surface.stop()
    assert not surface.is_started


def role_target(role: str, name: str) -> TargetLocator:
    return TargetLocator(
        strategy=LocatorStrategy.ROLE,
        role=role,
        value=name,
    )


@pytest.mark.asyncio
async def test_riverbank_workflow_uses_one_session_and_captures_screenshot(
    web_surface: PlaywrightWebSurface,
    live_server_url: str,
    tmp_path,
) -> None:
    await web_surface.navigate(f"{live_server_url}/riverbank/?scenario=normal")
    original_page = web_surface._page
    assert web_surface.is_started
    assert "RiverBank Credit Union" in await web_surface.page_title()
    home_observation = await web_surface.observe()
    assert any(
        control.name == "Open Member Services"
        for control in home_observation.controls
    )

    await web_surface.click(role_target("link", "Open Member Services"))
    identifier = LocatorBundle(
        primary=role_target("textbox", "Missing preferred name"),
        fallbacks=(
            TargetLocator(strategy=LocatorStrategy.LABEL, value="Member ID:"),
            TargetLocator(strategy=LocatorStrategy.CSS, value="#member-id"),
        ),
    )
    fill_result = await web_surface.fill(identifier, "10001")
    assert fill_result.resolution.fallback_index == 1
    assert fill_result.resolution.selected_strategy == LocatorStrategy.LABEL

    search_result = await web_surface.click(
        role_target("button", "Search Member")
    )
    assert search_result.resolution.fallback_index == 0
    assert "/members/10001" in await web_surface.current_url()
    await web_surface.click(role_target("link", "View Accounts"))
    await web_surface.click(role_target("link", "Open Savings Account"))

    balance = await web_surface.read(
        TargetLocator(
            strategy=LocatorStrategy.CSS,
            value='[data-field="savings-balance"]',
        )
    )
    assert balance.text == "$5,231.42"
    assert balance.resolution.selected_strategy == LocatorStrategy.CSS
    assert web_surface._page is original_page

    screenshot = await web_surface.screenshot(tmp_path / "riverbank.png")
    assert screenshot.path.endswith("riverbank.png")
    assert (tmp_path / "riverbank.png").stat().st_size > 0


@pytest.mark.asyncio
async def test_metro_can_be_operated_by_the_same_surface_abstraction(
    web_surface: PlaywrightWebSurface,
    live_server_url: str,
) -> None:
    await web_surface.navigate(f"{live_server_url}/metro/?scenario=normal")
    await web_surface.click(role_target("link", "Open Customer Services"))
    await web_surface.fill(
        TargetLocator(
            strategy=LocatorStrategy.LABEL,
            value="Customer Number:",
        ),
        "10001",
    )
    await web_surface.click(role_target("button", "Find Customer"))
    await web_surface.click(role_target("link", "View Deposit Accounts"))
    await web_surface.click(role_target("link", "Open Share Savings"))

    balance = await web_surface.read(
        TargetLocator(
            strategy=LocatorStrategy.CSS,
            value='[data-field="savings-balance"]',
        )
    )
    assert balance.text == "$5,231.42"
    assert "Metro Community Credit Union" in await web_surface.page_title()


@pytest.mark.asyncio
async def test_missing_control_raises_typed_error(
    web_surface: PlaywrightWebSurface,
    live_server_url: str,
) -> None:
    await web_surface.navigate(f"{live_server_url}/riverbank/")

    with pytest.raises(TargetNotFoundError) as captured:
        await web_surface.click(role_target("button", "Control That Does Not Exist"))

    assert captured.value.context.action == "click"
    assert captured.value.context.timeout_ms == 1_500
    assert "Control That Does Not Exist" in (captured.value.context.target or "")


@pytest.mark.asyncio
async def test_slow_load_and_exceptional_states_are_observable(
    web_surface: PlaywrightWebSurface,
    live_server_url: str,
) -> None:
    started_at = monotonic()
    await web_surface.navigate(
        f"{live_server_url}/riverbank/members/10001/accounts?scenario=slow_load"
    )
    elapsed = monotonic() - started_at
    assert elapsed >= settings.slow_load_seconds - 0.15
    await web_surface.wait_for(role_target("link", "Open Savings Account"))

    await web_surface.navigate(
        f"{live_server_url}/riverbank/members/10001/accounts"
        "?scenario=unexpected_dialog"
    )
    dialog_observation = await web_surface.observe()
    assert len(dialog_observation.dialogs) == 1
    assert dialog_observation.dialogs[0].name == "System Notice"
    assert "Nightly statement preparation" in dialog_observation.dialogs[0].text

    await web_surface.navigate(
        f"{live_server_url}/riverbank/members/10001/accounts"
        "?scenario=session_expired"
    )
    expired_observation = await web_surface.observe()
    assert "Session Expired" in expired_observation.visible_text
    assert "Session Expired" in expired_observation.headings
    assert not expired_observation.dialogs


@pytest.mark.asyncio
async def test_surface_start_and_stop_are_clean_and_idempotent() -> None:
    surface = PlaywrightWebSurface(
        PlaywrightSurfaceConfig(headless=True, action_timeout_ms=1_000)
    )

    await surface.start()
    await surface.start()
    assert surface.is_started
    await surface.stop()
    await surface.stop()
    assert not surface.is_started
