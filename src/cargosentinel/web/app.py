"""Chat web de solo lectura (FastAPI) detrás del AI Gateway.

Flujo de `/api/chat`: middleware (contexto, límite de cuerpo) -> contrato Pydantic ->
input guardrail sobre mensaje e historial -> router y tool loop (resultados aislados) ->
output guardrail (DLP) -> respuesta. Cada bloqueo queda en `audit_log`.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

import uvicorn
from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from cargosentinel.contracts.tool_loop import MaxIterationsError, run_tool_loop
from cargosentinel.contracts.tools import ToolSpec
from cargosentinel.core.config import Settings, get_settings
from cargosentinel.core.errors import AllProvidersFailedError, ProviderError
from cargosentinel.core.llm_client import LLMClient, LLMResponse, build_llm_client
from cargosentinel.core.prompts import PromptKit
from cargosentinel.mcp_layer.client import MCPToolset
from cargosentinel.memory.consolidate import consolidate_session, needs_consolidation
from cargosentinel.memory.memories import MemoryStore
from cargosentinel.memory.session import (
    SESSION_ID_PATTERN,
    DatabaseSessionStore,
    SessionAccessError,
    SessionState,
    SessionStore,
    Turn,
    compact,
    history_messages,
)
from cargosentinel.repositories.db import make_engine, make_session_factory
from cargosentinel.security.audit import bind_context, current_context
from cargosentinel.security.gateway import SecurityGateway, build_database_gateway
from cargosentinel.security.middleware import SecurityGatewayMiddleware
from cargosentinel.services.chat_router import OFF_TOPIC_REPLY, route_message
from cargosentinel.services.ingestion import refresh_from_sources
from cargosentinel.tools import build_memory_tools, build_read_only_tools
from cargosentinel.tools.knowledge import default_deps
from cargosentinel.web.refresh import ExternalEventsRefresher, RefreshStatus

logger = logging.getLogger(__name__)
WEB_DIR = Path(__file__).resolve().parent
MAX_HISTORY_MESSAGES = 10
MAX_MESSAGE_CHARS = 2_000
PROMPT_NAME = "operations_chat"
GENERAL_PROMPT_NAME = "general_chat"
BLOCKED_INPUT_REPLY = (
    "Tu mensaje fue bloqueado por la política de seguridad: contiene instrucciones que "
    "intentan modificar el comportamiento del asistente. Reformula tu consulta operativa."
)


class HistoryMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str

    @field_validator("content")
    @classmethod
    def _clip(cls, value: str) -> str:
        return value[:MAX_MESSAGE_CHARS]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_MESSAGE_CHARS)
    ]
    history: list[HistoryMessage] | None = None
    # Con session_id el historial vive en el servidor y `history` se ignora.
    session_id: Annotated[str, StringConstraints(pattern=SESSION_ID_PATTERN)] | None = None

    @field_validator("history")
    @classmethod
    def _recent(cls, value: list[HistoryMessage] | None) -> list[HistoryMessage]:
        return (value or [])[-MAX_HISTORY_MESSAGES:]


class ToolUsage(BaseModel):
    name: str
    ok: bool


class ChatResponse(BaseModel):
    answer: str
    route: str
    knowledge_hint: str | None = None
    session_id: str | None = None
    tools_used: list[ToolUsage] = Field(default_factory=list)
    provider: str
    model: str
    latency_ms: int


class RefreshResponse(BaseModel):
    status: RefreshStatus


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"error": message})


def _validation_message(error: RequestValidationError) -> str:
    first = error.errors()[0]
    if first["type"] in {"json_invalid", "model_attributes_type", "dict_type", "missing"} and (
        tuple(first["loc"]) == ("body",)
    ):
        return "El cuerpo debe ser un objeto JSON."
    where = ".".join(str(part) for part in first["loc"] if part != "body")
    return f"{where}: {first['msg']}" if where else first["msg"]


def create_app(
    *,
    settings: Settings | None = None,
    client: LLMClient | None = None,
    session_factory: Callable[[], Session] | None = None,
    refresher: ExternalEventsRefresher | None = None,
    tools: list[ToolSpec] | None = None,
    gateway: SecurityGateway | None = None,
    sessions: SessionStore | None = None,
    memories: MemoryStore | None = None,
) -> FastAPI:
    """Crea la aplicación e inyecta dependencias opcionales para pruebas."""
    settings = settings or get_settings()
    client = client or build_llm_client(settings)
    session_factory = session_factory or make_session_factory(make_engine(settings.database_url))
    gateway = gateway or build_database_gateway(session_factory)
    refresher = refresher or ExternalEventsRefresher(
        lambda: refresh_from_sources(session_factory, gateway=gateway)
    )
    knowledge = default_deps()
    sessions = sessions or DatabaseSessionStore(session_factory)
    memories = memories or MemoryStore(session_factory, knowledge.embedder)
    toolset: MCPToolset | None = None
    if tools is None and settings.tool_transport == "mcp":
        toolset = MCPToolset()
    elif tools is None:
        tools = build_read_only_tools(session_factory, knowledge)
    prompts = PromptKit()
    templates = Jinja2Templates(directory=WEB_DIR / "templates")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        nonlocal tools
        if toolset is None:
            yield
            return
        await run_in_threadpool(toolset.__enter__)
        # El server MCP corre con su propio actor; la memoria debe filtrarse por el de la
        # petición web, así que esa tool se ejecuta en este proceso.
        local = build_memory_tools(session_factory, knowledge.embedder)
        local_names = {spec.name for spec in local}
        tools = [spec for spec in toolset.tools() if spec.name not in local_names] + local
        try:
            yield
        finally:
            await run_in_threadpool(toolset.__exit__, None, None, None)

    app = FastAPI(
        title="CargoSentinel", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    app.add_middleware(SecurityGatewayMiddleware)
    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")

    @app.exception_handler(RequestValidationError)
    async def _invalid_request(_: Request, error: RequestValidationError) -> JSONResponse:
        return _error(400, _validation_message(error))

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        return templates.TemplateResponse(request, "chat.html")

    @app.post("/api/external-events/refresh", status_code=202, response_model=RefreshResponse)
    def refresh_external_events() -> RefreshResponse:
        return RefreshResponse(status=refresher.trigger())

    @app.post("/api/chat", response_model=ChatResponse)
    def chat(payload: ChatRequest, background: BackgroundTasks):
        refresher.trigger()
        history = [item.model_dump() for item in payload.history or []]
        state: SessionState | None = None
        if payload.session_id:
            try:
                state = sessions.load(payload.session_id, current_context().actor)
            except SessionAccessError:
                return _error(404, "No existe esa sesión.")
            except SQLAlchemyError:
                logger.warning("Sesiones no disponibles; se usa el historial del cliente")
            if state is not None:
                history = history_messages(state)

        screened = gateway.screen_untrusted(
            [payload.message, *(item["content"] for item in history)], action="chat_message"
        )
        if not screened.allowed:
            return _error(400, BLOCKED_INPUT_REPLY)

        if state is not None and _safely(compact, client, prompts, sessions, state):
            history = history_messages(state)
        response = _respond(payload.message, history)
        if isinstance(response, ChatResponse) and state is not None:
            response.session_id = state.id
            turns = [Turn("user", payload.message), Turn("assistant", response.answer)]
            if _safely(sessions.append, state, turns) is not None and needs_consolidation(state):
                background.add_task(_consolidate, state)
        return response

    def _safely(fn, *args):
        """La memoria nunca tumba el chat: si la base falla, se responde sin ella."""
        try:
            result = fn(*args)
        except SQLAlchemyError:
            logger.warning("Falló la memoria de sesión", exc_info=True)
            return None
        return True if result is None else result

    def _consolidate(state: SessionState) -> None:
        with bind_context(actor=state.actor, origin="memory"):
            try:
                consolidate_session(client, prompts, sessions, memories, gateway, state)
            except Exception:
                logger.warning("No se pudo consolidar la sesión %s", state.id, exc_info=True)

    def _respond(message: str, history: list[dict[str, str]]) -> ChatResponse | JSONResponse:
        try:
            routing = route_message(client, prompts, message, history)
            route = routing.decision.route
            hint = routing.decision.knowledge_hint
            router_ms = routing.response.latency_ms if routing.response else 0.0
            if route == "off_topic":
                return _answer(OFF_TOPIC_REPLY, route, routing.response, router_ms)
            if route == "general":
                response = _general_answer(message, history)
                return _answer(response.text, route, response, router_ms + response.latency_ms)
            result = _operations_answer(message, history, hint)
        except (AllProvidersFailedError, ProviderError) as error:
            detail = gateway.sanitize_output(str(error), action="chat_error").text
            return _error(502, f"No pude obtener una respuesta del modelo: {detail}")
        except MaxIterationsError as error:
            return _error(502, f"{error} Intenta una pregunta más específica.")

        return _answer(
            result.text,
            route,
            result.response,
            router_ms + result.total_latency_ms,
            tools_used=[ToolUsage(name=call.name, ok=call.ok) for call in result.invocations],
            knowledge_hint=hint,
        )

    def _render(name: str, message: str, history: list[dict[str, str]], hint: str | None = None):
        prompt = prompts.get(name)
        system, user = prompt.render(
            message=message,
            now=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
            knowledge_hint=hint,
        )
        log_extra = {"prompt_name": prompt.name, "prompt_version": prompt.version}
        return prompt, [system, *history, user], log_extra

    def _general_answer(message: str, history: list[dict[str, str]]):
        prompt, messages, log_extra = _render(GENERAL_PROMPT_NAME, message, history)
        return client.generate(messages, log_extra=log_extra, **prompt.model_params)

    def _operations_answer(message: str, history: list[dict[str, str]], hint: str | None):
        prompt, messages, log_extra = _render(PROMPT_NAME, message, history, hint)
        return run_tool_loop(
            client, messages, tools, log_extra=log_extra, gateway=gateway, **prompt.model_params
        )

    def _answer(
        text: str,
        route: str,
        response: LLMResponse | None,
        latency_ms: float,
        tools_used: list[ToolUsage] | None = None,
        knowledge_hint: str | None = None,
    ) -> ChatResponse:
        sanitized = gateway.sanitize_output(text.strip(), action=f"chat_answer:{route}")
        return ChatResponse(
            answer=sanitized.text,
            route=route,
            knowledge_hint=knowledge_hint,
            tools_used=tools_used or [],
            provider=response.provider if response else "none",
            model=response.model if response else "none",
            latency_ms=round(latency_ms),
        )

    return app


def main() -> None:
    uvicorn.run(create_app, factory=True, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
