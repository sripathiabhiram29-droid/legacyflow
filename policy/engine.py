"""Explicit deterministic allowlist and risk policy evaluation."""

from ipaddress import ip_address
from urllib.parse import urlparse

from policy.config import load_policy_config
from policy.models import (
    PolicyActionRequest,
    PolicyConfig,
    PolicyDecision,
    PolicyDecisionType,
    PolicyRiskClass,
)
from policy.rules import classify_action_risk


class PolicyEngine:
    def __init__(self, config: PolicyConfig | None = None) -> None:
        self.config = config or load_policy_config()

    def evaluate(self, request: PolicyActionRequest) -> PolicyDecision:
        parsed = urlparse(request.url)
        origin = self._origin(parsed)
        route = parsed.path or "/"
        risk = classify_action_risk(
            action=request.action,
            target=request.target,
            declared_risk=request.declared_risk,
        )

        if request.action not in self.config.allowed_actions:
            return self._decision(
                request,
                decision=PolicyDecisionType.BLOCK,
                rule_id="ACTION_NOT_ALLOWED",
                reason=f"Action type is not allowlisted: {request.action}",
                risk=risk,
                origin=origin,
                route=route,
            )

        if not self._origin_allowed(parsed):
            return self._decision(
                request,
                decision=PolicyDecisionType.BLOCK,
                rule_id="ORIGIN_NOT_ALLOWED",
                reason=f"Navigation origin is not allowlisted: {origin}",
                risk=risk,
                origin=origin,
                route=route,
            )

        if not any(route.startswith(prefix) for prefix in self.config.allowed_route_prefixes):
            return self._decision(
                request,
                decision=PolicyDecisionType.BLOCK,
                rule_id="ROUTE_NOT_ALLOWED",
                reason=f"Application route is not allowlisted: {route}",
                risk=risk,
                origin=origin,
                route=route,
            )

        configured = self.config.risk_decisions[risk]
        if configured == PolicyDecisionType.ALLOW:
            rule_id = "READ_ONLY_ALLOWED"
            reason = "Read-only action is allowed within the application allowlist."
        elif risk == PolicyRiskClass.REVERSIBLE_WRITE:
            rule_id = "REVERSIBLE_WRITE_CONFIRMATION_REQUIRED"
            reason = "A reversible write requires explicit human confirmation."
        else:
            rule_id = "IRREVERSIBLE_CONFIRMATION_REQUIRED"
            reason = "An irreversible action requires explicit human confirmation."
        return self._decision(
            request,
            decision=configured,
            rule_id=rule_id,
            reason=reason,
            risk=risk,
            origin=origin,
            route=route,
        )

    @staticmethod
    def _origin(parsed) -> str:
        if not parsed.scheme or not parsed.hostname:
            return "invalid-origin"
        port = f":{parsed.port}" if parsed.port is not None else ""
        return f"{parsed.scheme}://{parsed.hostname}{port}"

    def _origin_allowed(self, parsed) -> bool:
        if not parsed.scheme or not parsed.hostname:
            return False
        candidate_port = parsed.port
        for allowed_origin in self.config.allowed_origins:
            allowed = urlparse(allowed_origin)
            if parsed.scheme != allowed.scheme or parsed.hostname != allowed.hostname:
                continue
            if candidate_port == allowed.port:
                return True
            if self.config.allow_any_loopback_port and self._is_loopback(parsed.hostname):
                return True
        return False

    @staticmethod
    def _is_loopback(hostname: str) -> bool:
        try:
            return ip_address(hostname).is_loopback
        except ValueError:
            return hostname == "localhost"

    @staticmethod
    def _decision(
        request: PolicyActionRequest,
        *,
        decision: PolicyDecisionType,
        rule_id: str,
        reason: str,
        risk,
        origin: str,
        route: str,
    ) -> PolicyDecision:
        return PolicyDecision(
            decision=decision,
            rule_id=rule_id,
            reason=reason,
            risk=risk,
            action=request.action,
            source=request.source,
            step_id=request.step_id,
            origin=origin,
            route=route,
            target=request.target,
        )
