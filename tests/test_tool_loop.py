import json

import pytest
from pydantic import BaseModel

from cargosentinel.contracts.tool_loop import (
    MAX_TOOL_RESULT_CHARS,
    MaxIterationsError,
    run_tool_loop,
)
from cargosentinel.contracts.tools import ToolSpec
from cargosentinel.core.llm_client import LLMResponse, ToolCall
from cargosentinel.security.context import unwrap_untrusted

MESSAGES = [{"role": "user", "content": "¿Qué hay con ORD-1001?"}]


class Args(BaseModel):
    reference: str


def tool(handler) -> ToolSpec:
    return ToolSpec(name="get_order", description="d", args_model=Args, handler=handler)


def call(call_id: str = "c1", arguments: str = '{"reference": "ORD-1001"}') -> ToolCall:
    return ToolCall(id=call_id, name="get_order", arguments=arguments)


def test_answers_directly_without_tools(make_client):
    client, provider = make_client(["Hola"])
    result = run_tool_loop(client, MESSAGES, [tool(lambda a: {})], temperature=0)
    assert result.text == "Hola"
    assert result.invocations == []
    assert provider.calls[0][1]["tools"][0]["function"]["name"] == "get_order"


def test_executes_requested_tools_and_feeds_results_back(make_client):
    client, provider = make_client([[call()], "La orden está asignada."])
    result = run_tool_loop(client, MESSAGES, [tool(lambda a: {"status": "allocated"})])

    assert result.text == "La orden está asignada."
    assert [(i.name, i.ok) for i in result.invocations] == [("get_order", True)]
    assert result.total_latency_ms == 2.0
    history = provider.calls[1][0]
    assert history[-2]["tool_calls"][0]["id"] == "c1"
    assert json.loads(unwrap_untrusted(history[-1]["content"])) == {"status": "allocated"}
    assert MESSAGES == [{"role": "user", "content": "¿Qué hay con ORD-1001?"}]


def test_invalid_arguments_are_reported_to_the_model(make_client):
    client, provider = make_client([[call(arguments='{"x": 1}')], "Necesito una referencia."])
    result = run_tool_loop(client, MESSAGES, [tool(lambda a: {})])
    assert result.invocations[0].ok is False
    assert "Argumentos inválidos" in provider.calls[1][0][-1]["content"]


def test_oversized_results_are_replaced_by_an_error(make_client):
    client, provider = make_client([[call()], "ok"])
    run_tool_loop(client, MESSAGES, [tool(lambda a: {"data": "x" * MAX_TOOL_RESULT_CHARS})])
    assert "demasiado grande" in provider.calls[1][0][-1]["content"]


def test_stops_after_max_iterations(make_client):
    client, _ = make_client([[call("a")], [call("b")]])
    with pytest.raises(MaxIterationsError):
        run_tool_loop(client, MESSAGES, [tool(lambda a: {})], max_iters=2)


def test_as_message_keeps_provider_extra_content():
    extra = {"google": {"thought_signature": "sig"}}
    response = LLMResponse(
        text="",
        provider="gemini",
        model="m",
        tokens_in=0,
        tokens_out=0,
        latency_ms=0,
        tool_calls=[ToolCall(id="c1", name="get_order", arguments="{}", extra_content=extra)],
    )
    message = response.as_message()
    assert message["content"] is None
    assert message["tool_calls"][0]["extra_content"] == extra
