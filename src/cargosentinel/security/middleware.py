"""Middleware ASGI del gateway: contexto de auditoría, límite de cuerpo y cabeceras.

El actor sale de `X-Actor-Id` mientras no exista autenticación; es una etiqueta de
trazabilidad, no una identidad verificada, y no debe usarse para autorizar.
"""

from __future__ import annotations

import json
import re
import uuid

from cargosentinel.security.audit import bind_context

DEFAULT_MAX_BODY_BYTES = 64 * 1024
_SAFE_ID = re.compile(r"^[A-Za-z0-9._:@-]{1,64}$")
_SECURITY_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
)


def _header(scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key == name:
            return value.decode("latin-1")
    return None


def _safe(value: str | None) -> str | None:
    return value if value and _SAFE_ID.match(value) else None


class SecurityGatewayMiddleware:
    def __init__(self, app, *, max_body_bytes: int = DEFAULT_MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _safe(_header(scope, b"x-request-id")) or uuid.uuid4().hex
        actor = _safe(_header(scope, b"x-actor-id")) or "anonymous"
        origin = f"api:{scope['method']} {scope['path']}"[:128]

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend(_SECURITY_HEADERS)
                headers.append((b"x-request-id", request_id.encode()))
                if scope["path"].startswith("/api/"):
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        length = _header(scope, b"content-length")
        if length is not None and (not length.isdigit() or int(length) > self.max_body_bytes):
            await self._reject(
                send_with_headers, 413, "El cuerpo de la petición es demasiado grande."
            )
            return

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    raise ValueError("Cuerpo de la petición excede el límite.")
            return message

        with bind_context(request_id=request_id, actor=actor, origin=origin):
            await self.app(scope, limited_receive, send_with_headers)

    @staticmethod
    async def _reject(send, status: int, error: str) -> None:
        body = json.dumps({"error": error}, ensure_ascii=False).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
