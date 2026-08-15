"""Small finite recovery policy for known transient replay conditions."""

from dataclasses import dataclass
from time import monotonic

from runtime.models import RecoveryCondition, RecoveryEvent, RecoveryResult
from surface.base import Surface
from surface.errors import SurfaceError
from surface.models import LocatorBundle, LocatorResolutionEvidence


@dataclass(frozen=True)
class RecoveryResolution:
    recovered: bool
    events: tuple[RecoveryEvent, ...]
    resolution: LocatorResolutionEvidence | None = None


class DeterministicRecoveryPolicy:
    """Use finite Surface waits; never poll forever or request model guidance."""

    def __init__(self, *, max_attempts: int = 1) -> None:
        if not 0 <= max_attempts <= 3:
            raise ValueError("max_attempts must be between 0 and 3")
        self.max_attempts = max_attempts

    async def recover_slow_load(
        self,
        *,
        surface: Surface,
        step_id: str,
        progress_target: LocatorBundle,
    ) -> RecoveryResolution:
        events: list[RecoveryEvent] = []
        for attempt in range(1, self.max_attempts + 1):
            started_at = monotonic()
            try:
                wait_result = await surface.wait_for(progress_target)
            except SurfaceError:
                events.append(
                    RecoveryEvent(
                        condition=RecoveryCondition.SLOW_LOAD,
                        step_id=step_id,
                        attempt=attempt,
                        result=RecoveryResult.EXHAUSTED,
                        duration_ms=max(
                            0,
                            round((monotonic() - started_at) * 1_000),
                        ),
                        current_url=await self._safe_current_url(surface),
                    )
                )
                continue

            events.append(
                RecoveryEvent(
                    condition=RecoveryCondition.SLOW_LOAD,
                    step_id=step_id,
                    attempt=attempt,
                    result=RecoveryResult.RECOVERED,
                    duration_ms=max(
                        0,
                        round((monotonic() - started_at) * 1_000),
                    ),
                    current_url=wait_result.url,
                    resolved_locator=wait_result.resolution,
                )
            )
            return RecoveryResolution(
                recovered=True,
                events=tuple(events),
                resolution=wait_result.resolution,
            )
        return RecoveryResolution(recovered=False, events=tuple(events))

    @staticmethod
    async def _safe_current_url(surface: Surface) -> str | None:
        try:
            return await surface.current_url()
        except SurfaceError:
            return None
