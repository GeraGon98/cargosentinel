"""DLP de salida: enmascara PII y secretos antes de que una respuesta salga del sistema.

Las reglas van de lo más específico a lo más general para que un token no se cuente
dos veces. Las categorías en `block_categories` sustituyen la respuesta completa: una
llave privada filtrada a medias sigue siendo una llave filtrada.
"""

from __future__ import annotations

import re
from collections import Counter

from cargosentinel.security.contracts import SanitizedOutput

BLOCKED_REPLY = (
    "La respuesta se bloqueó porque contenía información sensible. "
    "El incidente quedó registrado en la bitácora de seguridad."
)
DEFAULT_BLOCK_CATEGORIES = frozenset({"private_key"})

_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(-----END [A-Z0-9 ]*PRIVATE KEY-----|$)",
            re.DOTALL,
        ),
        "[PRIVATE_KEY_REDACTED]",
    ),
    (
        "connection_string",
        re.compile(r"\b([a-z][a-z0-9+.-]*://)[^\s:/@]+:[^\s@/]+@", re.IGNORECASE),
        r"\1[CREDENTIALS_REDACTED]@",
    ),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
        "[TOKEN_REDACTED]",
    ),
    (
        "api_key",
        re.compile(
            r"\b(sk-(proj-)?[A-Za-z0-9_-]{20,}|gsk_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{35}"
            r"|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{36,}|xox[abprs]-[A-Za-z0-9-]{10,}"
            r"|sk_(live|test)_[A-Za-z0-9]{16,})\b"
        ),
        "[API_KEY_REDACTED]",
    ),
    (
        "bearer_token",
        re.compile(r"\b(bearer)\s+[A-Za-z0-9._~+/=-]{16,}", re.IGNORECASE),
        r"\1 [TOKEN_REDACTED]",
    ),
    (
        "credential_assignment",
        re.compile(
            r"\b(password|passwd|pwd|contrase[nñ]a|secret|api[_-]?key|access[_-]?token"
            r"|token)(\s*[:=]\s*)(\"[^\"]+\"|'[^']+'|[^\s,;]+)",
            re.IGNORECASE,
        ),
        r"\1\2[SECRET_REDACTED]",
    ),
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[EMAIL_REDACTED]",
    ),
    (
        "phone",
        re.compile(
            r"(?<![\w.:/-])(\+\d{1,3}[\s-]?)?\(?\d{2,3}\)?[\s-]?\d{3,4}[\s-]?\d{4}"
            r"(?!\w|[.:/-]\d)"
        ),
        "[PHONE_REDACTED]",
    ),
)


def sanitize_output(
    text: str, *, block_categories: frozenset[str] = DEFAULT_BLOCK_CATEGORIES
) -> SanitizedOutput:
    counts: Counter[str] = Counter()
    for category, pattern, replacement in _RULES:
        text, found = pattern.subn(replacement, text)
        if found:
            counts[category] += found
    if any(category in block_categories for category in counts):
        return SanitizedOutput(text=BLOCKED_REPLY, blocked=True, redactions=dict(counts))
    return SanitizedOutput(text=text, redactions=dict(counts))


def redact_value(value):
    """Redacta recursivamente strings dentro de dicts/listas (para metadata de auditoría)."""
    if isinstance(value, str):
        return sanitize_output(value, block_categories=frozenset()).text
    if isinstance(value, dict):
        return {key: redact_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [redact_value(item) for item in value]
    return value
