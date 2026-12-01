import pytest
from pydantic import SecretStr

from cargosentinel.core.config import Settings
from cargosentinel.core.errors import LLMConfigurationError
from cargosentinel.core.llm_client import build_llm_client


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, database_url="postgresql+psycopg://x", **overrides)


def test_defaults_resolve_from_provider_preset():
    s = settings(primary="groq")
    assert s.provider_model("groq") == "openai/gpt-oss-120b"
    assert s.provider_base_url("groq") == "https://api.groq.com/openai/v1"


def test_explicit_model_and_url_win_over_preset():
    s = settings(ollama_model="qwen3", ollama_base_url="http://gpu:11434/v1")
    assert (s.provider_model("ollama"), s.provider_base_url("ollama")) == (
        "qwen3",
        "http://gpu:11434/v1",
    )


def test_missing_key_fails_when_building_client():
    with pytest.raises(LLMConfigurationError, match="GROQ_API_KEY"):
        build_llm_client(settings(primary="groq", fallbacks=[]))


def test_ollama_needs_no_key():
    client = build_llm_client(settings(primary="ollama", fallbacks=[]))
    assert client.provider.name == "ollama"
    assert client.provider.supports_json_object


def test_builds_groq_with_gemini_fallback():
    client = build_llm_client(
        settings(
            primary="groq",
            fallbacks=["gemini"],
            groq_api_key=SecretStr("groq-key"),
            gemini_api_key=SecretStr("gemini-key"),
        )
    )
    assert [provider.name for provider in client.providers] == ["groq", "gemini"]
    assert client.providers[1].model == "gemini-3.5-flash-lite"


def test_database_url_is_required(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="database_url"):
        Settings(_env_file=None)
