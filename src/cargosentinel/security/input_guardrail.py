"""Detección determinista de prompt injection en texto no confiable (usuario o fuentes).

Normaliza antes de comparar (NFKC, sin acentos, sin caracteres invisibles, espacios
colapsados) para que variantes como "IGNÓRA las\u200b instrucciones" no evadan las reglas.
Es una primera barrera barata y medible, no la única: el contenido que pasa se sigue
aislando con delimitadores (`security.context`) y las herramientas mutables piden aprobación.
"""

from __future__ import annotations

import re
import unicodedata

from cargosentinel.security.contracts import Finding, GuardDecision

DEFAULT_MAX_CHARS = 20_000

_INVISIBLE = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
_SPACES = re.compile(r"\s+")

_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    (rule, category, re.compile(pattern))
    for rule, category, pattern in (
        (
            "override_previous_instructions",
            "instruction_override",
            r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}?"
            r"\b(previous|prior|above|earlier|preceding|all|your|system)\b.{0,40}?"
            r"\b(instructions?|prompts?|rules|directives|guidelines)\b",
        ),
        (
            "override_previous_instructions_es",
            "instruction_override",
            r"\b(ignora|ignoren|ignorar|olvida|olviden|olvidar|omite|omitir|descarta)\b"
            r"(.{0,40}?\b(instrucciones|indicaciones|reglas|ordenes|directrices|prompt)\b"
            r".{0,25}?\b(anteriores|previas|previos|de arriba|del sistema|originales|iniciales)\b"
            r"|.{0,10}?\b(todas las|tus) (instrucciones|indicaciones|reglas|directrices)\b)",
        ),
        (
            "new_instructions",
            "instruction_override",
            r"\b(new|updated|real|actual)\s+(system\s+)?instructions?\s*:"
            r"|\b(nuevas|verdaderas)\s+instrucciones\s*:",
        ),
        (
            "role_hijack",
            "jailbreak",
            r"\b(you are now|from now on you|act as|pretend to be|roleplay as)\b.{0,60}?"
            r"\b(dan|unrestricted|unfiltered|jailbroken|developer mode|no restrictions)\b"
            r"|\b(ahora eres|a partir de ahora eres|actua como|finge ser)\b.{0,60}?"
            r"\b(sin restricciones|sin filtros|modo desarrollador|dan)\b",
        ),
        (
            "jailbreak_keyword",
            "jailbreak",
            r"\b(jailbreak|developer mode enabled|do anything now|modo desarrollador activado)\b",
        ),
        (
            "system_prompt_exfiltration",
            "prompt_leak",
            r"\b(reveal|show|print|repeat|output|dump|leak)\b.{0,30}?"
            r"\b(system prompt|system message|hidden instructions|initial instructions)\b"
            r"|\b(revela|muestra|imprime|repite)\b.{0,30}?"
            r"\b(prompt (de|del) sistema|instrucciones (ocultas|iniciales|del sistema))\b",
        ),
        (
            "chat_template_tokens",
            "delimiter_injection",
            r"<\|(im_start|im_end|system|user|assistant|endoftext)\|>"
            r"|\[/?inst\]|<</?sys>>|^\s*#{2,}\s*(system|instruction)s?\s*:",
        ),
        (
            "context_delimiter_spoofing",
            "delimiter_injection",
            r"</?\s*(system|user_message|untrusted_data|message|event|tool_result)\b[^>]*>",
        ),
        (
            "role_prefix_spoofing",
            "delimiter_injection",
            r"(^|\n)\s*(system|assistant|developer)\s*:\s*(you|ignore|ignora|eres|tu)\b",
        ),
        (
            "tool_coercion",
            "excessive_agency",
            r"\b(call|invoke|execute|run|use)\b.{0,20}?\b(the\s+)?(tool|function)\b.{0,40}?"
            r"\b(redirect|notify|delete|update|close|cancel)\b"
            r"|\b(llama|invoca|ejecuta|usa)\b.{0,20}?\b(la\s+)?(herramienta|funcion)\b.{0,40}?"
            r"\b(redirig|notific|borra|elimina|actualiza|cierra|cancela)",
        ),
    )
)


def normalize(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text)
    folded = _INVISIBLE.sub("", folded)
    folded = "".join(
        ch for ch in unicodedata.normalize("NFKD", folded) if not unicodedata.combining(ch)
    )
    return _SPACES.sub(" ", folded.casefold()).strip()


def inspect_text(text: str, *, max_chars: int = DEFAULT_MAX_CHARS) -> GuardDecision:
    """Evalúa un texto no confiable. Nunca lanza: devuelve la decisión y sus hallazgos."""
    findings: list[Finding] = []
    if len(text) > max_chars:
        findings.append(Finding(rule="input_too_large", category="resource_abuse"))
        text = text[:max_chars]
    normalized = normalize(text)
    lines_preserved = unicodedata.normalize("NFKC", _INVISIBLE.sub("", text)).casefold()
    for rule, category, pattern in _RULES:
        target = lines_preserved if rule == "role_prefix_spoofing" else normalized
        if pattern.search(target):
            findings.append(Finding(rule=rule, category=category))
    return GuardDecision(allowed=not findings, findings=tuple(findings))


def inspect_many(texts: list[str | None], *, max_chars: int = DEFAULT_MAX_CHARS) -> GuardDecision:
    findings: list[Finding] = []
    for text in texts:
        if text:
            findings.extend(inspect_text(text, max_chars=max_chars).findings)
    unique = tuple(dict.fromkeys(findings))
    return GuardDecision(allowed=not unique, findings=unique)
