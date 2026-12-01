import pytest

from cargosentinel.core.prompts import PromptKit, PromptNotFoundError
from cargosentinel.services.event_matching import find_affected_shipments
from cargosentinel.services.risk_assessment import PROMPT_NAME, render_risk_prompt
from tests.conftest import NOW, make_event, make_shipment


def test_risk_prompt_has_exactly_one_active_version():
    prompt = PromptKit().get(PROMPT_NAME)
    assert prompt.version in PromptKit().versions(PROMPT_NAME)
    assert prompt.model_params["temperature"] == 0


def test_risk_prompt_renders_event_shipment_and_cargo():
    event = make_event()
    (match,) = find_affected_shipments(event, [make_shipment()])
    system, user = render_risk_prompt(PromptKit().get(PROMPT_NAME), event, match, now=NOW)

    assert system["role"] == "system" and "no confiable" in system["content"]
    assert "<event>" in user["content"] and "</event>" in user["content"]
    assert "referencia: SHP-0001" in user["content"]
    assert "40 x Vacunas refrigeradas (caja)" in user["content"]
    assert match.rationale in user["content"]


@pytest.mark.parametrize("name", ["operations_chat", "general_chat"])
def test_chat_prompts_wrap_the_user_message(name):
    system, user = PromptKit().get(name).render(message="¿Qué es FOB?", now="2026-10-12")
    assert "2026-10-12" in system["content"]
    assert user["content"].startswith("<user_message>") and "¿Qué es FOB?" in user["content"]


def test_router_prompt_renders_with_and_without_context():
    prompt = PromptKit().get("chat_router")
    _, empty = prompt.render(message="hola", context=[])
    assert "<context>" not in empty["content"] and "<message>\nhola" in empty["content"]
    _, user = prompt.render(
        message="¿y la segunda?", context=[{"role": "assistant", "content": "ORD-1001, ORD-1002"}]
    )
    assert "assistant: ORD-1001, ORD-1002" in user["content"]
    assert user["content"].index("<context>") < user["content"].index("<message>")


def test_missing_variable_fails_loudly():
    with pytest.raises(ValueError, match="Falta una variable"):
        PromptKit().get(PROMPT_NAME).render(event=make_event())


def test_unknown_prompt_or_version():
    with pytest.raises(PromptNotFoundError):
        PromptKit().get("no_existe")
    with pytest.raises(PromptNotFoundError, match="v99"):
        PromptKit().get(PROMPT_NAME, 99)


def test_two_active_versions_are_rejected(tmp_path):
    folder = tmp_path / "demo"
    folder.mkdir()
    for version in (1, 2):
        (folder / f"v{version}.yaml").write_text(
            f"name: demo\nversion: {version}\nactive: true\ndescription: d\n"
            "model_params: {}\nsystem: s\nuser: u\n",
            encoding="utf-8",
        )
    with pytest.raises(ValueError, match="más de una versión activa"):
        PromptKit(tmp_path).get("demo")
