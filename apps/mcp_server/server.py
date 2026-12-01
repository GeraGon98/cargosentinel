"""Punto de entrada stdio: `uv run cargosentinel-mcp` o `python -m apps.mcp_server.server`."""

from cargosentinel.mcp_layer.server import build_server, main

__all__ = ["build_server", "main"]

if __name__ == "__main__":
    main()
