"""Concise discovery instructions and bounded decision context."""

from discovery.models import DiscoveryDecisionRequest


DISCOVERY_SYSTEM_PROMPT = """You discover one workflow in a constrained business application.
You receive a goal and a structured observation of the current surface.
Choose exactly one allowed action.

Rules:
- Observe only what is present. Do not invent controls, labels, values, or results.
- Prefer role plus accessible name, then label, placeholder, visible text, and only then CSS.
- Click and fill only controls supported by the current observation.
- Stay within the supplied application origin. Do not perform destructive or unrelated work.
- Use a short reason describing the action rationale, not hidden reasoning.
- Finish as soon as the requested output is reliably visible, and include key/value output entries.
- If safe progress is impossible, escalate instead of guessing.

Observe. Choose one action. Do not invent UI elements."""


def build_decision_context(request: DiscoveryDecisionRequest) -> str:
    """Serialize only the already-bounded request fields for one model call."""

    return request.model_dump_json(indent=2)
