"""Abstract contract implemented by every computer-surface adapter."""

from abc import ABC, abstractmethod
from pathlib import Path

from surface.locators import SurfaceTarget
from surface.models import (
    InteractionResult,
    NavigationResult,
    ReadResult,
    ScreenshotResult,
    SurfaceObservation,
    WaitResult,
)


class Surface(ABC):
    """Portable async interface used by future discovery and replay layers."""

    @abstractmethod
    async def start(self) -> None:
        """Allocate resources for one live surface session."""

    @abstractmethod
    async def stop(self) -> None:
        """Release all resources owned by the surface."""

    @abstractmethod
    async def navigate(self, url: str) -> NavigationResult:
        """Navigate the current surface session to a URL."""

    @abstractmethod
    async def observe(self) -> SurfaceObservation:
        """Return a concise structured view of the current surface."""

    @abstractmethod
    async def click(self, target: SurfaceTarget) -> InteractionResult:
        """Click a deterministically resolved target."""

    @abstractmethod
    async def fill(self, target: SurfaceTarget, value: str) -> InteractionResult:
        """Replace the value of a deterministically resolved target."""

    @abstractmethod
    async def read(self, target: SurfaceTarget) -> ReadResult:
        """Read visible text from a deterministically resolved target."""

    @abstractmethod
    async def wait_for(self, target: SurfaceTarget) -> WaitResult:
        """Wait a finite interval for a target to become visible."""

    @abstractmethod
    async def screenshot(self, path: str | Path) -> ScreenshotResult:
        """Capture the current surface to a file."""

    @abstractmethod
    async def current_url(self) -> str:
        """Return the current surface location."""

    @abstractmethod
    async def page_title(self) -> str:
        """Return the current surface title."""

    def session_identity(self) -> str:
        """Return an opaque identity for this live surface instance.

        Concrete adapters may include context/page identity. The default keeps
        test and alternate surfaces compatible while still proving that a
        handoff retained the same Surface object.
        """

        return f"{type(self).__module__}.{type(self).__qualname__}:{id(self):x}"

    async def __aenter__(self) -> "Surface":
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.stop()
