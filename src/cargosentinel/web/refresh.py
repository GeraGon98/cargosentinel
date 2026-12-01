"""Refresco de señales externas disparado por el chat, con TTL y en segundo plano.

Nunca bloquea una petición: si toca refrescar, lanza un hilo y responde de inmediato.
El TTL corre desde el intento, no desde el éxito, para no saturar una fuente caída.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Literal

DEFAULT_TTL_SECONDS = 600

RefreshStatus = Literal["started", "running", "fresh"]

log = logging.getLogger(__name__)


class ExternalEventsRefresher:
    def __init__(
        self,
        refresh: Callable[[], object],
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        run_in_background: bool = True,
    ) -> None:
        self._refresh = refresh
        self._ttl = ttl_seconds
        self._clock = clock
        self._background = run_in_background
        self._lock = threading.Lock()
        self._running = False
        self._last_attempt: float | None = None

    def trigger(self) -> RefreshStatus:
        with self._lock:
            if self._running:
                return "running"
            now = self._clock()
            if self._last_attempt is not None and now - self._last_attempt < self._ttl:
                return "fresh"
            self._running = True
            self._last_attempt = now
        if self._background:
            threading.Thread(target=self._run, name="external-refresh", daemon=True).start()
        else:
            self._run()
        return "started"

    def _run(self) -> None:
        try:
            self._refresh()
        except Exception:
            log.exception("Falló el refresco de eventos externos")
        finally:
            with self._lock:
                self._running = False
