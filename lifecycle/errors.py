"""Lifecycle transition and deterministic approval errors."""


class LifecycleError(RuntimeError):
    """Base capability lifecycle error."""


class IllegalLifecycleTransition(LifecycleError):
    """A requested status transition is not permitted."""


class ApprovalBlocked(LifecycleError):
    def __init__(self, reasons: tuple[str, ...]) -> None:
        self.reasons = reasons
        super().__init__("capability approval blocked: " + "; ".join(reasons))
