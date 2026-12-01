"""Configuración de CargoSentinel, leída de variables de entorno y del archivo `.env`."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ProviderName = Literal["gemini", "groq", "ollama"]
EmbedProviderName = Literal["gemini", "ollama", "fake"]


@dataclass(frozen=True)
class ProviderPreset:
    base_url: str
    default_model: str
    requires_api_key: bool
    supports_json_schema: bool
    supports_json_object: bool


# Capacidades verificadas en el repositorio del bootcamp (README, "Capacidades por proveedor").
PROVIDER_PRESETS: dict[str, ProviderPreset] = {
    "gemini": ProviderPreset(
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        default_model="gemini-3.5-flash-lite",
        requires_api_key=True,
        supports_json_schema=True,
        supports_json_object=False,
    ),
    "groq": ProviderPreset(
        base_url="https://api.groq.com/openai/v1",
        default_model="openai/gpt-oss-120b",
        requires_api_key=True,
        supports_json_schema=True,
        supports_json_object=True,
    ),
    "ollama": ProviderPreset(
        base_url="http://localhost:11434/v1",
        default_model="qwen3:8b",
        requires_api_key=False,
        supports_json_schema=False,
        supports_json_object=True,
    ),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str

    primary: ProviderName = "groq"
    fallbacks: list[ProviderName] = Field(default_factory=lambda: ["gemini"])

    gemini_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    gemini_model: str = PROVIDER_PRESETS["gemini"].default_model
    groq_model: str = PROVIDER_PRESETS["groq"].default_model
    ollama_model: str = PROVIDER_PRESETS["ollama"].default_model
    ollama_base_url: str = PROVIDER_PRESETS["ollama"].base_url

    timeout_s: float = 30
    # En CPU, procesar un ciclo de tools (~4k tokens de entrada) tarda más de un minuto.
    ollama_timeout_s: float = 180
    max_retries: int = 2
    log_path: Path = Path("logs/llm_calls.jsonl")
    # "mcp": el chat consume las tools del server MCP por stdio; "local": en el mismo proceso.
    tool_transport: Literal["mcp", "local"] = "mcp"

    embed_provider: EmbedProviderName = "gemini"
    gemini_embed_model: str = "gemini-embedding-2"
    ollama_embed_model: str = "nomic-embed-text"
    # Debe coincidir con `EMBED_DIM` de las columnas `vector`; bge-m3 (1024) exige migrar.
    embed_dim: int = 768
    embed_cache_path: Path = Path(".cache/embeddings.sqlite")
    docs_path: Path = Path("data/docs")
    graph_path: Path = Path("var/graph.json")

    def provider_preset(self, provider: ProviderName) -> ProviderPreset:
        return PROVIDER_PRESETS[provider]

    def provider_api_key(self, provider: ProviderName) -> SecretStr | None:
        return getattr(self, f"{provider}_api_key", None)

    def provider_model(self, provider: ProviderName) -> str:
        return getattr(self, f"{provider}_model")

    def provider_timeout_s(self, provider: ProviderName) -> float:
        return self.ollama_timeout_s if provider == "ollama" else self.timeout_s

    def provider_base_url(self, provider: ProviderName) -> str:
        if provider == "ollama":
            return self.ollama_base_url
        return self.provider_preset(provider).base_url


@lru_cache
def get_settings() -> Settings:
    """Devuelve la configuración, creada la primera vez que se pide (no al importar)."""
    return Settings()
