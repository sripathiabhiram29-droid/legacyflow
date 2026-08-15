"""Typed policy configuration and enforcement failures."""


class PolicyError(RuntimeError):
    """Base class for deterministic policy-layer failures."""


class PolicyConfigurationError(PolicyError):
    """The human-readable policy configuration is invalid."""


class PolicyBlockedError(PolicyError):
    """An action was forbidden by an explicit policy rule."""


class PolicyConfirmationRequired(PolicyError):
    """An action cannot execute until a later human-control stage."""
