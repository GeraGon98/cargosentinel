import json

import httpx
import pytest

from cargosentinel.core import llm_client
from cargosentinel.core.errors import (
    AllProvidersFailedError,
    PermanentProviderError,
    TransientProviderError,
)
from cargosentinel.core.llm_client import LLMClient, OpenAICompatibleProvider, ToolCall
from cargosentinel.core.logger import CallLogger
from tests.conftest import FakeProvider

SECRET_PROMPT = [{"role": "user", "content": "texto confidencial del prompt"}]


def read_log(tmp_path) -> list[dict]:
    lines = (tmp_path / "llm_calls.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_retries_transient_errors_then_succeeds(make_client, tmp_path):
    client, provider = make_client([TransientProviderError("fake", "429", 429), "ok"])

    response = client.generate(SECRET_PROMPT, log_extra={"prompt_name": "p", "prompt_version": 1})

    assert response.text == "ok"
    assert len(provider.calls) == 2
    events = read_log(tmp_path)
    assert [e["success"] for e in events] == [False, True]
    assert events[0]["error_type"] == "TransientProviderError"
    assert events[1]["attempt"] == 1 and events[1]["prompt_version"] == 1


def test_waits_what_the_provider_asks_for_up_to_a_cap(tmp_path):
    slept = []
    provider = FakeProvider(
        [
            TransientProviderError("fake", "429", 429, retry_after=7.5),
            TransientProviderError("fake", "429", 429, retry_after=600),
            "ok",
        ]
    )
    client = LLMClient(
        provider, CallLogger(tmp_path / "log.jsonl"), max_retries=2, sleep=slept.append
    )

    assert client.generate(SECRET_PROMPT).text == "ok"
    assert slept[0] == 7.5
    assert slept[1] == llm_client.MAX_RETRY_AFTER_S


def test_provider_reads_retry_after_header(monkeypatch):
    response = httpx.Response(429, text="slow down", headers={"retry-after": "3.2"})
    p = provider(monkeypatch, response, {})
    with pytest.raises(TransientProviderError) as info:
        p.generate(SECRET_PROMPT)
    assert info.value.retry_after == 3.2


def test_permanent_errors_are_not_retried(make_client):
    client, provider = make_client([PermanentProviderError("fake", "401", 401), "nunca"])
    with pytest.raises(AllProvidersFailedError):
        client.generate(SECRET_PROMPT)
    assert len(provider.calls) == 1


def test_gives_up_after_max_retries(make_client):
    client, provider = make_client([TransientProviderError("fake", "503", 503)] * 3)
    with pytest.raises(AllProvidersFailedError):
        client.generate(SECRET_PROMPT)
    assert len(provider.calls) == 3


def test_uses_fallback_after_primary_failure(tmp_path):
    primary = FakeProvider([PermanentProviderError("groq", "401", 401)])
    fallback = FakeProvider(['{"ok": true}'])
    primary.name, primary.model = "groq", "groq-model"
    fallback.name, fallback.model = "gemini", "gemini-model"
    client = LLMClient(
        [primary, fallback],
        CallLogger(tmp_path / "llm_calls.jsonl"),
        max_retries=0,
    )

    response = client.generate(SECRET_PROMPT)

    assert response.provider == "gemini"
    assert len(primary.calls) == len(fallback.calls) == 1
    events = read_log(tmp_path)
    assert events[0]["fallback"] is False
    assert events[1]["fallback"] is True


def provider(monkeypatch, response: httpx.Response, sent: dict) -> OpenAICompatibleProvider:
    def fake_post(url, *, json, headers, timeout):
        sent.update(url=url, json=json, headers=headers)
        return response

    monkeypatch.setattr(llm_client.httpx, "post", fake_post)
    return OpenAICompatibleProvider(
        name="groq",
        base_url="https://api.example.com/v1/",
        model="m-1",
        api_key="sk-test",
        timeout_s=5,
        supports_json_schema=True,
        supports_json_object=True,
    )


def test_provider_sends_openai_payload_and_parses_usage(monkeypatch):
    body = {
        "model": "m-1-2026",
        "choices": [{"message": {"content": '{"ok": true}'}}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3},
    }
    sent: dict = {}
    p = provider(monkeypatch, httpx.Response(200, json=body), sent)

    response = p.generate(SECRET_PROMPT, temperature=0)

    assert sent["url"] == "https://api.example.com/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer sk-test"
    assert sent["json"] == {"model": "m-1", "messages": SECRET_PROMPT, "temperature": 0}
    assert (response.text, response.model) == ('{"ok": true}', "m-1-2026")
    assert (response.tokens_in, response.tokens_out) == (12, 3)


def test_provider_parses_tool_calls(monkeypatch):
    body = {
        "choices": [
            {
                "message": {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "get_order", "arguments": '{"reference":"x"}'},
                            "extra_content": {"google": {"thought_signature": "s"}},
                        }
                    ],
                }
            }
        ],
    }
    p = provider(monkeypatch, httpx.Response(200, json=body), {})

    response = p.generate(SECRET_PROMPT, tools=[])

    assert response.text == ""
    (call,) = response.tool_calls
    assert (call.id, call.name, call.arguments) == ("call_1", "get_order", '{"reference":"x"}')
    assert response.as_message()["tool_calls"][0]["extra_content"]["google"]["thought_signature"]


def test_log_records_tool_names_but_not_arguments(make_client, tmp_path):
    client, _ = make_client([[ToolCall(id="c", name="get_order", arguments='{"secreto": 1}')]])
    client.generate(SECRET_PROMPT)
    raw = (tmp_path / "llm_calls.jsonl").read_text(encoding="utf-8")
    assert read_log(tmp_path)[0]["tool_calls"] == ["get_order"]
    assert "secreto" not in raw


@pytest.mark.parametrize(
    ("status", "error"),
    [(429, TransientProviderError), (503, TransientProviderError), (401, PermanentProviderError)],
)
def test_provider_maps_http_status_to_error_kind(monkeypatch, status, error):
    p = provider(monkeypatch, httpx.Response(status, text="nope"), {})
    with pytest.raises(error) as info:
        p.generate(SECRET_PROMPT)
    assert info.value.status_code == status


def test_provider_rejects_malformed_body(monkeypatch):
    p = provider(monkeypatch, httpx.Response(200, json={"choices": []}), {})
    with pytest.raises(PermanentProviderError, match="respuesta inesperada"):
        p.generate(SECRET_PROMPT)


def test_log_never_contains_prompt_text(make_client, tmp_path):
    client, _ = make_client(["respuesta"])
    client.generate(SECRET_PROMPT)
    raw = (tmp_path / "llm_calls.jsonl").read_text(encoding="utf-8")
    assert "confidencial" not in raw and "respuesta" not in raw
    assert read_log(tmp_path)[0]["prompt_chars"] == len(SECRET_PROMPT[0]["content"])
