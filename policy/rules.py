"""Deterministic action-risk classification and URL helpers."""

from urllib.parse import urljoin

from policy.models import PolicyRiskClass
from surface.models import LocatorBundle, TargetLocator


_RISK_ORDER = {
    PolicyRiskClass.READ_ONLY: 0,
    PolicyRiskClass.REVERSIBLE_WRITE: 1,
    PolicyRiskClass.IRREVERSIBLE: 2,
}

_IRREVERSIBLE_TERMS = (
    "confirm account closure",
    "close account",
    "transfer funds",
    "confirm transfer",
    "delete account",
)
_REVERSIBLE_WRITE_TERMS = (
    "submit address change",
    "modify address",
    "update nickname",
    "save changes",
    "submit change",
)


def target_text(target: LocatorBundle | TargetLocator | None) -> str:
    if target is None:
        return ""
    locators = target.ordered() if isinstance(target, LocatorBundle) else (target,)
    return " ".join(locator.value for locator in locators).lower()


def classify_action_risk(
    *,
    action: str,
    target: LocatorBundle | TargetLocator | None,
    declared_risk: PolicyRiskClass,
) -> PolicyRiskClass:
    """Return the highest declared or exact rule-derived risk."""

    text = target_text(target)
    inferred = PolicyRiskClass.READ_ONLY
    if any(term in text for term in _IRREVERSIBLE_TERMS):
        inferred = PolicyRiskClass.IRREVERSIBLE
    elif any(term in text for term in _REVERSIBLE_WRITE_TERMS):
        inferred = PolicyRiskClass.REVERSIBLE_WRITE
    return max((declared_risk, inferred), key=_RISK_ORDER.__getitem__)


def resolve_action_url(candidate: str, current_url: str) -> str:
    return urljoin(current_url, candidate)
