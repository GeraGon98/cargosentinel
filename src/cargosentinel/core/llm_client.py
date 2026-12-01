"""Cliente LLM sobre cualquier API compatible con `/chat/completions` de OpenAI.

Se usa `httpx` directamente, sin SDKs: el proveedor se elige por configuración y el
resto del código no cambia.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from cargosentinel.core.config import Settings
from cargosentinel.core.errors import (
    AllProvidersFailedError,
    LLMConfigurationError,
    PermanentProviderError,
    ProviderError,
    TransientProviderError,
)
from cargosentinel.core.logger import CallLogger

TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504}
# Tope a lo que pide `retry-after`: más allá, mejor pasar al fallback que colgar el chat.
MAX_RETRY_AFTER_S = 20.0


@dataclass(frozen=True)
class ToolCall:
    """Herramienta pedida por el modelo. `arguments` es el JSON crudo; lo valida `execute_tool`."""

    id: str
    name: str
    arguments: str
    # Datos opacos del proveedor que deben reenviarse tal cual en el siguiente turno.
    # Gemini pone aquí su `thought_signature`; sin ella responde 400.
    extra_content: dict | None = field(default=None, compare=False, repr=False)

    def to_openai(self) -> dict:
        call = {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments},
        }
        if self.extra_content is not None:
            call["extra_content"] = self.extra_content
        return call


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    latency_ms: float
    tool_calls: list[ToolCall] = field(default_factory=list)

    def as_message(self) -> dict:
        """Mensaje `assistant` listo para agregarse al historial (formato OpenAI)."""
        message: dict = {"role": "assistant", "content": self.text or None}
        if self.tool_calls:
            message["tool_calls"] = [call.to_openai() for call in self.tool_calls]
        return message


class Provider(Protocol):
    name: str
    model: str
    supports_json_schema: bool
    supports_json_object: bool

    def generate(self, messages: list[dict], **params) -> LLMResponse: ...


class OpenAICompatibleProvider:
    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        model: str,
        api_key: str | None,
        timeout_s: float,
        supports_json_schema: bool,
        supports_json_object: bool,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._api_key = api_key
        self.timeout_s = timeout_s
        self.supports_json_schema = supports_json_schema
        self.supports_json_object = supports_json_object

    def generate(self, messages: list[dict], **params) -> LLMResponse:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        payload = {"model": self.model, "messages": messages, **params}

        start = time.perf_counter()
        try:
            response = httpx.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=headers,
                timeout=self.timeout_s,
            )
        except httpx.TimeoutException as e:
            raise TransientProviderError(self.name, f"timeout: {e}") from e
        except httpx.TransportError as e:
            raise TransientProviderError(self.name, f"error de conexión: {e}") from e
        latency_ms = (time.perf_counter() - start) * 1000

        if response.status_code in TRANSIENT_STATUS_CODES:
            raise TransientProviderError(
                self.name, _short(response), response.status_code, _retry_after(response)
            )
        if response.status_code >= 400:
            raise PermanentProviderError(self.name, _short(response), response.status_code)

        try:
            data = response.json()
            message = data["choices"][0]["message"]
            text = message.get("content") or ""
            tool_calls = [
                ToolCall(
                    id=call["id"],
                    name=call["function"]["name"],
                    arguments=call["function"].get("arguments") or "{}",
                    extra_content=call.get("extra_content"),
                )
                for call in message.get("tool_calls") or []
            ]
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise PermanentProviderError(
                self.name, f"respuesta inesperada: {e!r}", response.status_code
            ) from e

        usage = data.get("usage") or {}
        return LLMResponse(
            text=text,
            provider=self.name,
            model=data.get("model") or self.model,
            tokens_in=int(usage.get("prompt_tokens") or 0),
            tokens_out=int(usage.get("completion_tokens") or 0),
            latency_ms=latency_ms,
            tool_calls=tool_calls,
        )


def _retry_after(response: httpx.Response) -> float | None:
    try:
        return float(response.headers["retry-after"])
    except (KeyError, ValueError):
        return None


def _short(response: httpx.Response, limit: int = 200) -> str:
    """Resumen corto del cuerpo de error (nunca incluye los headers de la request)."""
    return " ".join(response.text.split())[:limit] or response.reason_phrase


class LLMClient:
    def __init__(
        self,
        providers: Provider | list[Provider],
        logger: CallLogger,
        max_retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.providers = providers if isinstance(providers, list) else [providers]
        if not self.providers:
            raise ValueError("LLMClient necesita al menos un proveedor.")
        self.logger = logger
        self.max_retries = max_retries
        self._sleep = sleep

    @property
    def provider(self) -> Provider:
        """Proveedor principal; se conserva para decidir el formato de salida inicial."""
        return self.providers[0]

    def generate(
        self, messages: list[dict], *, log_extra: dict | None = None, **params
    ) -> LLMResponse:
        """Llama al proveedor; reintenta errores transitorios con backoff 1 s, 2 s, 4 s..."""
        prompt_chars = sum(len(str(m.get("content") or "")) for m in messages)
        extra = log_extra or {}
        errors: list[ProviderError] = []
        request_attempt = 0
        for provider_index, provider in enumerate(self.providers):
            is_fallback = provider_index > 0
            for retry_attempt in range(self.max_retries + 1):
                start = time.perf_counter()
                try:
                    response = provider.generate(messages, **params)
                except ProviderError as error:
                    self.logger.log(
                        provider=provider.name,
                        model=provider.model,
                        tokens_in=0,
                        tokens_out=0,
                        latency_ms=(time.perf_counter() - start) * 1000,
                        success=False,
                        error_type=type(error).__name__,
                        prompt_chars=prompt_chars,
                        attempt=request_attempt,
                        fallback=is_fallback,
                        **extra,
                    )
                    request_attempt += 1
                    if (
                        isinstance(error, TransientProviderError)
                        and retry_attempt < self.max_retries
                    ):
                        backoff = 2**retry_attempt + random.uniform(0, 0.25)
                        requested = min(error.retry_after or 0, MAX_RETRY_AFTER_S)
                        self._sleep(max(backoff, requested))
                        continue
                    errors.append(error)
                    break
                self.logger.log(
                    provider=response.provider,
                    model=response.model,
                    tokens_in=response.tokens_in,
                    tokens_out=response.tokens_out,
                    latency_ms=response.latency_ms,
                    success=True,
                    error_type=None,
                    prompt_chars=prompt_chars,
                    attempt=request_attempt,
                    fallback=is_fallback,
                    tool_calls=[call.name for call in response.tool_calls] or None,
                    **extra,
                )
                return response
        raise AllProvidersFailedError(errors)


def build_llm_client(settings: Settings) -> LLMClient:
    providers = []
    for name in [settings.primary, *settings.fallbacks]:
        preset = settings.provider_preset(name)
        secret = settings.provider_api_key(name)
        api_key = secret.get_secret_value() if secret else None
        if preset.requires_api_key and not api_key:
            raise LLMConfigurationError(
                f"Falta la llave de {name}. Agrega {name.upper()}_API_KEY=... a tu .env "
                "o quita ese proveedor de PRIMARY/FALLBACKS."
            )
        providers.append(
            OpenAICompatibleProvider(
                name=name,
                base_url=settings.provider_base_url(name),
                model=settings.provider_model(name),
                api_key=api_key,
                timeout_s=settings.provider_timeout_s(name),
                supports_json_schema=preset.supports_json_schema,
                supports_json_object=preset.supports_json_object,
            )
        )
    return LLMClient(providers, CallLogger(settings.log_path), settings.max_retries)
