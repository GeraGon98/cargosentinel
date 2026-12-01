"""Errores del cliente LLM. Transitorios se reintentan; permanentes no."""

from __future__ import annotations


class LLMConfigurationError(ValueError):
    """La configuración no permite construir el cliente (por ejemplo, falta la llave)."""


class ProviderError(RuntimeError):
    def __init__(self, provider: str, message: str, status_code: int | None = None) -> None:
        super().__init__(f"[{provider}] {message}")
        self.provider = provider
        self.status_code = status_code


class TransientProviderError(ProviderError):
    """429, 5xx, timeouts y errores de red: vale la pena reintentar.

    `retry_after` son los segundos que el proveedor pidió esperar (header `retry-after`).
    """

    def __init__(
        self,
        provider: str,
        message: str,
        status_code: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(provider, message, status_code)
        self.retry_after = retry_after


class PermanentProviderError(ProviderError):
    """4xx (salvo 429) o respuestas mal formadas: reintentar no ayuda."""


class AllProvidersFailedError(RuntimeError):
    """Ningún proveedor de la cadena pudo responder."""

    def __init__(self, errors: list[ProviderError]) -> None:
        super().__init__(
            "Ningún proveedor pudo responder:\n"
            + "\n".join(f"- {type(error).__name__}: {error}" for error in errors)
        )
        self.errors = errors
