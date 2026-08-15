"""Errors raised by explicit same-session control transfer."""


class EscalationError(RuntimeError):
    """Base error for handoff coordination failures."""


class IllegalControlTransitionError(EscalationError):
    """The requested ownership-state transition is not permitted."""


class AutomationControlError(EscalationError):
    """Automation attempted to use a surface it does not currently own."""


class HumanControlError(EscalationError):
    """An operator attempted to use a surface outside the HUMAN interval."""


class HandoffSessionError(EscalationError):
    """The retained live surface could not complete handoff."""
