"""Punto de entrada ASGI: `uv run uvicorn apps.api.main:create_app --factory`."""

from cargosentinel.web.app import create_app

__all__ = ["create_app"]
