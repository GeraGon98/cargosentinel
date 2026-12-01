"""Registro estructurado de llamadas al LLM en JSONL (una línea por intento).

Nunca se escriben llaves, headers ni el texto del prompt o de la respuesta: del prompt
solo se guarda su tamaño en caracteres. De las herramientas solo se guardan sus nombres,
nunca sus argumentos.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path


class CallLogger:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def log(
        self,
        *,
        provider: str,
        model: str,
        tokens_in: int,
        tokens_out: int,
        latency_ms: float,
        success: bool,
        error_type: str | None,
        prompt_chars: int,
        attempt: int,
        fallback: bool,
        prompt_name: str | None = None,
        prompt_version: int | None = None,
        structured_schema: str | None = None,
        repair_attempt: int | None = None,
        tool_iteration: int | None = None,
        tool_calls: list[str] | None = None,
    ) -> dict:
        """Agrega un evento al archivo y lo devuelve.

        Un campo que no esté en la firma lanza `TypeError`: así nadie puede colar texto
        del prompt al log por accidente.
        """
        event = {
            "request_id": uuid.uuid4().hex[:8],
            "timestamp": datetime.now(UTC).isoformat(),
            "provider": provider,
            "model": model,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "latency_ms": round(latency_ms, 1),
            "success": success,
            "error_type": error_type,
            "prompt_chars": prompt_chars,
            "attempt": attempt,
            "fallback": fallback,
        }
        optional = {
            "prompt_name": prompt_name,
            "prompt_version": prompt_version,
            "structured_schema": structured_schema,
            "repair_attempt": repair_attempt,
            "tool_iteration": tool_iteration,
            "tool_calls": tool_calls,
        }
        event.update({key: value for key, value in optional.items() if value is not None})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event
