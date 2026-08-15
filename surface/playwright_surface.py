"""Playwright implementation of the portable web-surface contract."""

from dataclasses import dataclass
import os
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

from playwright.async_api import (
    Browser,
    BrowserContext,
    Error as PlaywrightError,
    Locator,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)
from pydantic import BaseModel, ConfigDict, Field

from surface.base import Surface
from surface.errors import (
    SurfaceError,
    SurfaceInteractionError,
    SurfaceNavigationError,
    SurfaceTimeoutError,
    TargetNotEnabledError,
    TargetNotFoundError,
    TargetNotVisibleError,
)
from surface.locators import SurfaceTarget, ordered_locators
from surface.models import (
    InteractionResult,
    LocatorResolutionEvidence,
    LocatorStrategy,
    NavigationResult,
    ObservedControl,
    ObservedDialog,
    ObservedApplicationState,
    ReadResult,
    ScreenshotResult,
    SurfaceObservation,
    TargetLocator,
    WaitResult,
)


def _headless_from_environment() -> bool:
    raw_value = os.getenv("LEGACYFLOW_HEADLESS", "true").strip().lower()
    if raw_value in {"1", "true", "yes", "on"}:
        return True
    if raw_value in {"0", "false", "no", "off"}:
        return False
    raise ValueError("LEGACYFLOW_HEADLESS must be true or false")


class PlaywrightSurfaceConfig(BaseModel):
    """Explicit browser and timeout configuration for one web surface."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    headless: bool = Field(default_factory=_headless_from_environment)
    action_timeout_ms: int = Field(default=7_000, ge=250, le=120_000)
    navigation_timeout_ms: int = Field(default=10_000, ge=250, le=120_000)
    viewport_width: int = Field(default=1280, ge=320, le=7680)
    viewport_height: int = Field(default=800, ge=240, le=4320)
    observation_text_limit: int = Field(default=8_000, ge=500, le=50_000)
    observation_control_limit: int = Field(default=100, ge=1, le=500)


@dataclass(frozen=True)
class _ResolvedTarget:
    locator: Locator
    evidence: LocatorResolutionEvidence


_OBSERVATION_SCRIPT = r"""
({ textLimit, controlLimit }) => {
  const compact = (value, limit = 500) => {
    if (!value) return null;
    const normalized = String(value).replace(/\s+/g, " ").trim();
    return normalized ? normalized.slice(0, limit) : null;
  };
  const isVisible = (element) => {
    const style = window.getComputedStyle(element);
    return style.display !== "none" &&
      style.visibility !== "hidden" &&
      style.opacity !== "0" &&
      element.getClientRects().length > 0;
  };
  const labelledByText = (element) => {
    const ids = (element.getAttribute("aria-labelledby") || "")
      .split(/\s+/)
      .filter(Boolean);
    return compact(ids.map((id) => document.getElementById(id)?.innerText || "").join(" "));
  };
  const labelText = (element) => {
    const labels = element.labels ? Array.from(element.labels) : [];
    return compact(labels.map((label) => label.innerText).join(" "));
  };
  const semanticRole = (element) => {
    const explicit = element.getAttribute("role");
    if (explicit) return explicit;
    const tag = element.tagName;
    if (tag === "A") return "link";
    if (tag === "BUTTON") return "button";
    if (tag === "SELECT") return "combobox";
    if (tag === "TEXTAREA") return "textbox";
    if (tag === "INPUT") {
      const type = (element.getAttribute("type") || "text").toLowerCase();
      if (["button", "submit", "reset"].includes(type)) return "button";
      if (type === "checkbox") return "checkbox";
      if (type === "radio") return "radio";
      return "textbox";
    }
    return null;
  };
  const controlKind = (element) => {
    const tag = element.tagName;
    const role = semanticRole(element);
    if (role === "link") return "link";
    if (role === "button") return "button";
    if (tag === "INPUT") return "text_input";
    if (tag === "SELECT") return "select";
    if (tag === "TEXTAREA") return "textarea";
    return "control";
  };
  const accessibleName = (element) => compact(
    element.getAttribute("aria-label") ||
    labelledByText(element) ||
    labelText(element) ||
    element.innerText ||
    element.getAttribute("value") ||
    element.getAttribute("placeholder") ||
    element.getAttribute("title")
  );

  const controlElements = Array.from(document.querySelectorAll(
    'a, button, input, select, textarea, [role="button"], [role="link"]'
  ));
  const controls = controlElements
    .filter(isVisible)
    .slice(0, controlLimit)
    .map((element) => {
      const tag = element.tagName;
      const inputType = (element.getAttribute("type") || "").toLowerCase();
      const canExposeValue = tag !== "INPUT" || inputType !== "password";
      const hasValue = ["INPUT", "SELECT", "TEXTAREA"].includes(tag);
      return {
        kind: controlKind(element),
        role: semanticRole(element),
        name: accessibleName(element),
        text: compact(element.innerText),
        label: labelText(element),
        value: canExposeValue && hasValue ? compact(element.value) : null,
        enabled: !element.disabled && element.getAttribute("aria-disabled") !== "true",
        visible: true,
      };
    });

  const dialogs = Array.from(document.querySelectorAll('[role="dialog"], dialog'))
    .filter(isVisible)
    .slice(0, 20)
    .map((element) => ({
      role: element.getAttribute("role") || "dialog",
      name: accessibleName(element),
      text: compact(element.innerText, 2_000) || "",
      visible: true,
    }));

  const applicationStates = Array.from(document.querySelectorAll('[data-state]'))
    .filter(isVisible)
    .slice(0, 20)
    .map((element) => ({
      code: compact(element.getAttribute('data-state'), 200),
      role: compact(element.getAttribute('role'), 100),
      visible: true,
    }))
    .filter((state) => state.code);

  const headings = Array.from(document.querySelectorAll(
    'h1, h2, h3, h4, h5, h6, [role="heading"]'
  ))
    .filter(isVisible)
    .slice(0, 50)
    .map((element) => compact(element.innerText))
    .filter(Boolean);

  return {
    visibleText: compact(document.body?.innerText || "", textLimit) || "",
    controls,
    dialogs,
    applicationStates,
    headings,
  };
}
"""


class PlaywrightWebSurface(Surface):
    """One Chromium context and page kept alive across every surface call."""

    def __init__(self, config: PlaywrightSurfaceConfig | None = None) -> None:
        self.config = config or PlaywrightSurfaceConfig()
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._session_token: str | None = None

    @property
    def is_started(self) -> bool:
        return self._page is not None and not self._page.is_closed()

    async def start(self) -> None:
        if self.is_started:
            return
        try:
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(
                headless=self.config.headless,
            )
            self._context = await self._browser.new_context(
                viewport={
                    "width": self.config.viewport_width,
                    "height": self.config.viewport_height,
                },
                ignore_https_errors=False,
                java_script_enabled=True,
            )
            self._page = await self._context.new_page()
            self._session_token = f"browser-session-{uuid4()}"
            self._page.set_default_timeout(self.config.action_timeout_ms)
            self._page.set_default_navigation_timeout(
                self.config.navigation_timeout_ms
            )
        except PlaywrightError as exc:
            await self._close_resources()
            raise SurfaceInteractionError(
                action="start",
                underlying_message=str(exc),
            ) from exc

    async def stop(self) -> None:
        close_error = await self._close_resources()
        if close_error is not None:
            raise SurfaceInteractionError(
                action="stop",
                underlying_message=str(close_error),
            ) from close_error

    async def _close_resources(self) -> Exception | None:
        first_error: Exception | None = None
        context, browser, playwright = (
            self._context,
            self._browser,
            self._playwright,
        )
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None
        self._session_token = None

        for close_operation in (
            context.close if context else None,
            browser.close if browser else None,
            playwright.stop if playwright else None,
        ):
            if close_operation is None:
                continue
            try:
                await close_operation()
            except Exception as exc:  # Cleanup must continue after one failure.
                first_error = first_error or exc
        return first_error

    def _require_page(self, action: str) -> Page:
        if not self.is_started or self._page is None:
            raise SurfaceInteractionError(
                action=action,
                underlying_message="Surface has not been started",
            )
        return self._page

    async def navigate(self, url: str) -> NavigationResult:
        page = self._require_page("navigate")
        try:
            await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=self.config.navigation_timeout_ms,
            )
            return NavigationResult(url=page.url, title=await page.title())
        except PlaywrightTimeoutError as exc:
            raise SurfaceTimeoutError(
                action="navigate",
                current_url=page.url,
                timeout_ms=self.config.navigation_timeout_ms,
                underlying_message=str(exc),
            ) from exc
        except PlaywrightError as exc:
            raise SurfaceNavigationError(
                action="navigate",
                current_url=page.url,
                underlying_message=str(exc),
            ) from exc

    async def observe(self) -> SurfaceObservation:
        page = self._require_page("observe")
        try:
            raw: dict[str, Any] = await page.evaluate(
                _OBSERVATION_SCRIPT,
                {
                    "textLimit": self.config.observation_text_limit,
                    "controlLimit": self.config.observation_control_limit,
                },
            )
            return SurfaceObservation(
                url=page.url,
                title=await page.title(),
                visible_text=raw["visibleText"],
                controls=tuple(ObservedControl.model_validate(item) for item in raw["controls"]),
                dialogs=tuple(ObservedDialog.model_validate(item) for item in raw["dialogs"]),
                application_states=tuple(
                    ObservedApplicationState.model_validate(item)
                    for item in raw["applicationStates"]
                ),
                headings=tuple(raw["headings"]),
            )
        except PlaywrightTimeoutError as exc:
            raise SurfaceTimeoutError(
                action="observe",
                current_url=page.url,
                timeout_ms=self.config.action_timeout_ms,
                underlying_message=str(exc),
            ) from exc
        except PlaywrightError as exc:
            raise SurfaceInteractionError(
                action="observe",
                current_url=page.url,
                underlying_message=str(exc),
            ) from exc

    async def click(self, target: SurfaceTarget) -> InteractionResult:
        page = self._require_page("click")
        resolved = await self._resolve_target(target, "click", require_enabled=True)
        try:
            await resolved.locator.click(timeout=self.config.action_timeout_ms)
            return InteractionResult(
                action="click",
                url=page.url,
                resolution=resolved.evidence,
            )
        except PlaywrightTimeoutError as exc:
            raise SurfaceTimeoutError(
                action="click",
                target=target,
                current_url=page.url,
                timeout_ms=self.config.action_timeout_ms,
                underlying_message=str(exc),
            ) from exc
        except PlaywrightError as exc:
            raise SurfaceInteractionError(
                action="click",
                target=target,
                current_url=page.url,
                underlying_message=str(exc),
            ) from exc

    async def fill(self, target: SurfaceTarget, value: str) -> InteractionResult:
        page = self._require_page("fill")
        resolved = await self._resolve_target(target, "fill", require_enabled=True)
        try:
            await resolved.locator.fill(value, timeout=self.config.action_timeout_ms)
            return InteractionResult(
                action="fill",
                url=page.url,
                resolution=resolved.evidence,
            )
        except PlaywrightTimeoutError as exc:
            raise SurfaceTimeoutError(
                action="fill",
                target=target,
                current_url=page.url,
                timeout_ms=self.config.action_timeout_ms,
                underlying_message=str(exc),
            ) from exc
        except PlaywrightError as exc:
            raise SurfaceInteractionError(
                action="fill",
                target=target,
                current_url=page.url,
                underlying_message=str(exc),
            ) from exc

    async def read(self, target: SurfaceTarget) -> ReadResult:
        page = self._require_page("read")
        resolved = await self._resolve_target(target, "read", require_enabled=False)
        try:
            text = (await resolved.locator.inner_text(
                timeout=self.config.action_timeout_ms
            )).strip()
            return ReadResult(
                text=text,
                url=page.url,
                resolution=resolved.evidence,
            )
        except PlaywrightTimeoutError as exc:
            raise SurfaceTimeoutError(
                action="read",
                target=target,
                current_url=page.url,
                timeout_ms=self.config.action_timeout_ms,
                underlying_message=str(exc),
            ) from exc
        except PlaywrightError as exc:
            raise SurfaceInteractionError(
                action="read",
                target=target,
                current_url=page.url,
                underlying_message=str(exc),
            ) from exc

    async def wait_for(self, target: SurfaceTarget) -> WaitResult:
        page = self._require_page("wait_for")
        resolved = await self._resolve_target(
            target,
            "wait_for",
            require_enabled=False,
        )
        return WaitResult(
            url=page.url,
            resolution=resolved.evidence,
        )

    async def screenshot(self, path: str | Path) -> ScreenshotResult:
        page = self._require_page("screenshot")
        destination = Path(path).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            await page.screenshot(path=str(destination), full_page=True)
            return ScreenshotResult(path=str(destination), url=page.url)
        except PlaywrightTimeoutError as exc:
            raise SurfaceTimeoutError(
                action="screenshot",
                current_url=page.url,
                timeout_ms=self.config.action_timeout_ms,
                underlying_message=str(exc),
            ) from exc
        except (OSError, PlaywrightError) as exc:
            raise SurfaceInteractionError(
                action="screenshot",
                current_url=page.url,
                underlying_message=str(exc),
            ) from exc

    async def current_url(self) -> str:
        return self._require_page("current_url").url

    async def page_title(self) -> str:
        page = self._require_page("page_title")
        try:
            return await page.title()
        except PlaywrightError as exc:
            raise SurfaceInteractionError(
                action="page_title",
                current_url=page.url,
                underlying_message=str(exc),
            ) from exc

    def session_identity(self) -> str:
        """Identify the exact Chromium context and page without exposing state."""

        if self._session_token is None or self._context is None or self._page is None:
            return "playwright-session:inactive"
        return (
            f"{self._session_token}:context-{id(self._context):x}"
            f":page-{id(self._page):x}"
        )

    def _playwright_locator(self, page: Page, target: TargetLocator) -> Locator:
        if target.strategy == LocatorStrategy.ROLE:
            assert target.role is not None
            return page.get_by_role(
                target.role,
                name=target.value,
                exact=target.exact,
            )
        if target.strategy == LocatorStrategy.LABEL:
            return page.get_by_label(target.value, exact=target.exact)
        if target.strategy == LocatorStrategy.PLACEHOLDER:
            return page.get_by_placeholder(target.value, exact=target.exact)
        if target.strategy == LocatorStrategy.TEXT:
            return page.get_by_text(target.value, exact=target.exact)
        return page.locator(target.value)

    async def _resolve_target(
        self,
        target: SurfaceTarget,
        action: str,
        *,
        require_enabled: bool,
    ) -> _ResolvedTarget:
        page = self._require_page(action)
        candidates = ordered_locators(target)
        saw_hidden = False
        saw_disabled = False
        saw_ambiguous = False

        async def inspect_candidate(
            candidate: TargetLocator,
            index: int,
        ) -> _ResolvedTarget | None:
            nonlocal saw_hidden, saw_disabled, saw_ambiguous
            playwright_locator = self._playwright_locator(page, candidate)
            count = await playwright_locator.count()
            if count == 0:
                return None
            if count > 1:
                saw_ambiguous = True
                return None
            if not await playwright_locator.is_visible():
                saw_hidden = True
                return None
            if require_enabled and not await playwright_locator.is_enabled():
                saw_disabled = True
                return None
            return _ResolvedTarget(
                locator=playwright_locator,
                evidence=LocatorResolutionEvidence(
                    selected_strategy=candidate.strategy,
                    selected_value=candidate.value,
                    selected_role=candidate.role,
                    fallback_index=index,
                ),
            )

        try:
            for index, candidate in enumerate(candidates):
                resolved = await inspect_candidate(candidate, index)
                if resolved is not None:
                    return resolved

            deadline = monotonic() + self.config.action_timeout_ms / 1_000
            for index, candidate in enumerate(candidates):
                remaining_ms = max(1, int((deadline - monotonic()) * 1_000))
                remaining_candidates = len(candidates) - index
                candidate_timeout = max(1, remaining_ms // remaining_candidates)
                playwright_locator = self._playwright_locator(page, candidate)
                try:
                    await playwright_locator.wait_for(
                        state="visible",
                        timeout=candidate_timeout,
                    )
                except PlaywrightTimeoutError:
                    continue
                resolved = await inspect_candidate(candidate, index)
                if resolved is not None:
                    return resolved
        except SurfaceError:
            raise
        except PlaywrightError as exc:
            raise SurfaceInteractionError(
                action=action,
                target=target,
                current_url=page.url,
                underlying_message=str(exc),
            ) from exc

        error_arguments = {
            "action": action,
            "target": target,
            "current_url": page.url,
            "timeout_ms": self.config.action_timeout_ms,
        }
        if saw_disabled:
            raise TargetNotEnabledError(**error_arguments)
        if saw_hidden:
            raise TargetNotVisibleError(**error_arguments)
        if saw_ambiguous:
            raise SurfaceInteractionError(
                **error_arguments,
                underlying_message="Locator candidates did not resolve uniquely",
            )
        raise TargetNotFoundError(**error_arguments)
