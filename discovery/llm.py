"""Replaceable model-provider seam for one typed discovery decision."""

from collections.abc import Mapping
import json
import os
import re
from typing import Any, Literal, Protocol, Sequence

from openai import AsyncOpenAI, OpenAIError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
)

from discovery.models import (
    DISCOVERY_DECISION_ADAPTER,
    DiscoveryDecision,
    DiscoveryDecisionEnvelope,
    DiscoveryDecisionRequest,
    LLMDecisionResult,
    TokenUsage,
)
from discovery.prompts import DISCOVERY_SYSTEM_PROMPT, build_decision_context


class LLMClientError(RuntimeError):
    pass


class ModelConfigurationError(LLMClientError):
    pass


class ModelOutputError(LLMClientError):
    pass


class SanitizedProviderError(BaseModel):
    """Allowlisted provider diagnostics safe to show and persist."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: Literal["OpenAI"] = "OpenAI"
    request: Literal["responses.parse"] = "responses.parse"
    model: str = Field(min_length=1, max_length=100)
    status_code: int | None = Field(default=None, ge=100, le=599)
    error_class: str = Field(min_length=1, max_length=100)
    error_type: str | None = Field(default=None, max_length=200)
    error_code: str | None = Field(default=None, max_length=200)
    message: str = Field(min_length=1, max_length=1_200)

    def safe_summary(self) -> str:
        return "OpenAI provider error: " + json.dumps(
            self.model_dump(mode="json"),
            ensure_ascii=True,
            sort_keys=True,
        )


_SECRET_ASSIGNMENT_PATTERN = re.compile(
    r"""
    ["']?\b(?:
        authorization|proxy-authorization|cookie|set-cookie|
        api[_-]?key|openai[_-]?api[_-]?key|
        access[_-]?token|refresh[_-]?token|password|secret
    )\b["']?(?:\s+header)?
    \s*[:=]\s*
    (?:bearer\s+)?(?:"[^"]*"|'[^']*'|[^\s,;]+)
    """,
    flags=re.IGNORECASE | re.VERBOSE,
)
_OPENAI_KEY_PATTERN = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")


def _sanitize_provider_text(
    value: object,
    *,
    known_secrets: Sequence[str] = (),
) -> str:
    text = " ".join(str(value).splitlines()).strip()
    for secret in known_secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    text = _SECRET_ASSIGNMENT_PATTERN.sub("[REDACTED]", text)
    text = _OPENAI_KEY_PATTERN.sub("[REDACTED]", text)
    return text[:1_200] or "OpenAI request failed without an error message"


def _optional_sanitized_text(
    value: object,
    *,
    known_secrets: Sequence[str] = (),
) -> str | None:
    if value is None:
        return None
    return _sanitize_provider_text(
        value,
        known_secrets=known_secrets,
    )[:200]


def _sanitized_openai_error(
    exc: OpenAIError,
    *,
    model: str,
    api_key: str,
) -> SanitizedProviderError:
    body: object = getattr(exc, "body", None)
    if isinstance(body, Mapping) and isinstance(body.get("error"), Mapping):
        body = body["error"]
    error_body = body if isinstance(body, Mapping) else {}
    known_secrets = (api_key,)

    provider_message = error_body.get("message")
    if provider_message is None:
        provider_message = getattr(exc, "message", None)
    if provider_message is None and isinstance(body, str):
        provider_message = body
    if provider_message is None:
        provider_message = str(exc)

    status_code = getattr(exc, "status_code", None)
    if not isinstance(status_code, int) or not 100 <= status_code <= 599:
        status_code = None

    error_type = error_body.get("type", getattr(exc, "type", None))
    error_code = error_body.get("code", getattr(exc, "code", None))
    return SanitizedProviderError(
        model=_sanitize_provider_text(model, known_secrets=known_secrets),
        status_code=status_code,
        error_class=type(exc).__name__,
        error_type=_optional_sanitized_text(
            error_type,
            known_secrets=known_secrets,
        ),
        error_code=_optional_sanitized_text(
            error_code,
            known_secrets=known_secrets,
        ),
        message=_sanitize_provider_text(
            provider_message,
            known_secrets=known_secrets,
        ),
    )


class ModelProviderError(LLMClientError):
    def __init__(self, error: str | SanitizedProviderError) -> None:
        self.details = error if isinstance(error, SanitizedProviderError) else None
        message = (
            error.safe_summary()
            if isinstance(error, SanitizedProviderError)
            else _sanitize_provider_text(error)
        )
        super().__init__(message)

    @classmethod
    def from_openai(
        cls,
        exc: OpenAIError,
        *,
        model: str,
        api_key: str,
    ) -> "ModelProviderError":
        return cls(
            _sanitized_openai_error(
                exc,
                model=model,
                api_key=api_key,
            )
        )


class LLMClient(Protocol):
    async def decide(
        self,
        request: DiscoveryDecisionRequest,
    ) -> LLMDecisionResult: ...


class OpenAIClientConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    api_key: SecretStr
    model: str = Field(default="gpt-5.6-terra", min_length=1, max_length=100)
    reasoning_effort: Literal["none", "low", "medium", "high"] = "low"
    max_output_tokens: int = Field(default=1_200, ge=200, le=8_000)

    @field_validator("api_key")
    @classmethod
    def require_api_key(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("OPENAI_API_KEY is required")
        return value

    @classmethod
    def from_environment(
        cls,
        *,
        model_override: str | None = None,
    ) -> "OpenAIClientConfig":
        api_key = os.getenv("OPENAI_API_KEY", "")
        if not api_key:
            raise ModelConfigurationError(
                "OPENAI_API_KEY is required for genuine discovery"
            )
        return cls(
            api_key=SecretStr(api_key),
            model=(
                model_override
                or os.getenv("LEGACYFLOW_MODEL")
                or "gpt-5.6-terra"
            ),
        )


class OpenAIResponsesClient:
    """Real OpenAI Responses API provider using strict structured output."""

    def __init__(
        self,
        config: OpenAIClientConfig,
        *,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self.config = config
        self._client = client or AsyncOpenAI(
            api_key=config.api_key.get_secret_value()
        )

    async def decide(
        self,
        request: DiscoveryDecisionRequest,
    ) -> LLMDecisionResult:
        try:
            response = await self._client.responses.parse(
                model=self.config.model,
                instructions=DISCOVERY_SYSTEM_PROMPT,
                input=build_decision_context(request),
                text_format=DiscoveryDecisionEnvelope,
                reasoning={"effort": self.config.reasoning_effort},
                max_output_tokens=self.config.max_output_tokens,
                text={"verbosity": "low"},
                store=False,
            )
        except ValidationError as exc:
            raise ModelOutputError(
                "OpenAI output failed strict decision validation"
            ) from exc
        except OpenAIError as exc:
            raise ModelProviderError.from_openai(
                exc,
                model=self.config.model,
                api_key=self.config.api_key.get_secret_value(),
            ) from exc

        parsed = response.output_parsed
        if parsed is None:
            raise ModelOutputError("OpenAI returned no validated decision")

        usage = response.usage
        input_details = getattr(usage, "input_tokens_details", None)
        return LLMDecisionResult(
            decision=parsed.decision,
            model=response.model,
            usage=TokenUsage(
                input_tokens=getattr(usage, "input_tokens", 0),
                cached_input_tokens=getattr(input_details, "cached_tokens", 0),
                output_tokens=getattr(usage, "output_tokens", 0),
                total_tokens=getattr(usage, "total_tokens", 0),
            ),
        )


ScriptedItem = DiscoveryDecision | dict[str, Any] | Exception


class ScriptedLLMClient:
    """Deterministic test client; never used by the real discovery command."""

    def __init__(self, decisions: Sequence[ScriptedItem]) -> None:
        self._decisions = list(decisions)
        self.requests: list[DiscoveryDecisionRequest] = []

    async def decide(
        self,
        request: DiscoveryDecisionRequest,
    ) -> LLMDecisionResult:
        self.requests.append(request)
        if not self._decisions:
            raise ModelProviderError("Scripted decision sequence exhausted")
        item = self._decisions.pop(0)
        if isinstance(item, Exception):
            if isinstance(item, LLMClientError):
                raise item
            raise ModelProviderError("Scripted model failure") from item
        try:
            decision = (
                item
                if not isinstance(item, dict)
                else DISCOVERY_DECISION_ADAPTER.validate_python(item)
            )
        except Exception as exc:
            raise ModelOutputError(
                "Scripted model output failed decision validation"
            ) from exc
        return LLMDecisionResult(decision=decision, model="scripted-test-client")
