"""Caso de uso: evaluar con el LLM el riesgo de un embarque vinculado a un evento."""

from __future__ import annotations

from datetime import UTC, datetime

from cargosentinel.contracts.events import ExternalEventInput
from cargosentinel.contracts.risk import EventShipmentMatch, RiskAlert
from cargosentinel.contracts.structured_output import StructuredResult, generate_structured
from cargosentinel.core.llm_client import LLMClient
from cargosentinel.core.prompts import Prompt, PromptKit

PROMPT_NAME = "risk_assessment"


class RiskAssessmentError(RuntimeError):
    """El LLM devolvió una alerta válida en forma pero incoherente con el embarque."""


def render_risk_prompt(
    prompt: Prompt,
    event: ExternalEventInput,
    match: EventShipmentMatch,
    now: datetime | None = None,
) -> list[dict]:
    return prompt.render(
        event=event,
        shipment=match.shipment,
        match_rationale=match.rationale,
        now=now or datetime.now(UTC),
    )


def assess_risk(
    client: LLMClient,
    event: ExternalEventInput,
    match: EventShipmentMatch,
    *,
    prompts: PromptKit | None = None,
    prompt_version: int | None = None,
) -> tuple[StructuredResult[RiskAlert], Prompt]:
    prompt = (prompts or PromptKit()).get(PROMPT_NAME, prompt_version)
    messages = render_risk_prompt(prompt, event, match)
    log_extra = {"prompt_name": prompt.name, "prompt_version": prompt.version}
    result = generate_structured(
        client, messages, RiskAlert, log_extra=log_extra, **prompt.model_params
    )
    expected = match.shipment.reference
    if result.value.shipment_reference != expected:
        raise RiskAssessmentError(
            f"La alerta habla de {result.value.shipment_reference}, pero el embarque "
            f"evaluado es {expected}."
        )
    return result, prompt
