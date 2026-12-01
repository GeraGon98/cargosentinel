"""Embeddings intercambiables: Gemini u Ollama por `/embeddings` compatible con OpenAI, o un
embedder falso y determinista para tests y para trabajar sin cuota.

Cada modelo espera la tarea en el texto (prefijos de documento y de consulta). Los vectores
se normalizan y se guardan en una caché SQLite por `sha256(model|dim|texto)`: un chunk que no
cambió no se vuelve a pagar.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
import sqlite3
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx

from cargosentinel.core.config import Settings
from cargosentinel.core.errors import (
    LLMConfigurationError,
    PermanentProviderError,
    TransientProviderError,
)

TRANSIENT_STATUS_CODES = {408, 429, 500, 502, 503, 504}
BATCH_SIZE = 32
_WORD = re.compile(r"\w+")
_STOPWORDS = frozenset(
    "que con por para los las del una uno unos unas como más mas pero sus este esta esto ese "
    "esa son está hay muy sin sobre entre cuando también desde hasta donde cada qué cómo "
    "cuál cuándo dónde quién the and for".split()
)


class EmbeddingProvider(Protocol):
    model: str
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


@dataclass(frozen=True)
class EmbedPreset:
    base_url: str
    doc_prefix: str
    query_prefix: str
    send_dimensions: bool


EMBED_PRESETS: dict[str, EmbedPreset] = {
    "gemini": EmbedPreset(
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        doc_prefix="title: none | text: ",
        query_prefix="task: search result | query: ",
        send_dimensions=True,
    ),
    "ollama": EmbedPreset(
        base_url="http://localhost:11434/v1",
        doc_prefix="search_document: ",
        query_prefix="search_query: ",
        send_dimensions=False,
    ),
}


def normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector))
    return [v / norm for v in vector] if norm else vector


class EmbeddingCache:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS embeddings (key TEXT PRIMARY KEY, vector TEXT)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    @staticmethod
    def key(model: str, dim: int, text: str) -> str:
        return hashlib.sha256(f"{model}|{dim}|{text}".encode()).hexdigest()

    def get_many(self, keys: list[str]) -> dict[str, list[float]]:
        found: dict[str, list[float]] = {}
        with self._connect() as db:
            for start in range(0, len(keys), 500):
                part = keys[start : start + 500]
                marks = ",".join("?" * len(part))
                rows = db.execute(
                    f"SELECT key, vector FROM embeddings WHERE key IN ({marks})", part
                )
                found.update({key: json.loads(vector) for key, vector in rows})
        return found

    def put_many(self, items: dict[str, list[float]]) -> None:
        with self._connect() as db:
            db.executemany(
                "INSERT OR REPLACE INTO embeddings (key, vector) VALUES (?, ?)",
                [(key, json.dumps(vector)) for key, vector in items.items()],
            )


class OpenAICompatibleEmbedder:
    def __init__(
        self,
        *,
        name: str,
        model: str,
        dim: int,
        preset: EmbedPreset,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_s: float = 30,
        cache: EmbeddingCache | None = None,
        max_retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
        post: Callable[..., httpx.Response] = httpx.post,
    ) -> None:
        self.name = name
        self.model = model
        self.dim = dim
        self.preset = preset
        self.base_url = (base_url or preset.base_url).rstrip("/")
        self.timeout_s = timeout_s
        self.cache = cache
        self.max_retries = max_retries
        self._api_key = api_key
        self._sleep = sleep
        self._post = post

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embed([self.preset.doc_prefix + text for text in texts])

    def embed_query(self, text: str) -> list[float]:
        return self._embed([self.preset.query_prefix + text])[0]

    def _embed(self, texts: list[str]) -> list[list[float]]:
        keys = [EmbeddingCache.key(self.model, self.dim, text) for text in texts]
        found = self.cache.get_many(keys) if self.cache else {}
        missing = list(dict.fromkeys(t for t, k in zip(texts, keys, strict=True) if k not in found))
        new: dict[str, list[float]] = {}
        for start in range(0, len(missing), BATCH_SIZE):
            batch = missing[start : start + BATCH_SIZE]
            for text, vector in zip(batch, self._with_retries(batch), strict=True):
                new[EmbeddingCache.key(self.model, self.dim, text)] = vector
        if self.cache and new:
            self.cache.put_many(new)
        found.update(new)
        return [found[key] for key in keys]

    def _with_retries(self, batch: list[str]) -> list[list[float]]:
        for attempt in range(self.max_retries + 1):
            try:
                return self._request(batch)
            except TransientProviderError as error:
                if attempt == self.max_retries:
                    raise
                self._sleep(max(2**attempt + random.uniform(0, 0.25), error.retry_after or 0))
        raise AssertionError("inalcanzable")  # pragma: no cover

    def _request(self, batch: list[str]) -> list[list[float]]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        payload: dict = {"model": self.model, "input": batch}
        if self.preset.send_dimensions:
            payload["dimensions"] = self.dim
        try:
            response = self._post(
                f"{self.base_url}/embeddings", json=payload, headers=headers, timeout=self.timeout_s
            )
        except httpx.TransportError as e:
            raise TransientProviderError(self.name, f"error de conexión: {e}") from e
        if response.status_code in TRANSIENT_STATUS_CODES:
            raise TransientProviderError(self.name, response.text[:200], response.status_code)
        if response.status_code >= 400:
            raise PermanentProviderError(self.name, response.text[:200], response.status_code)
        try:
            data = sorted(response.json()["data"], key=lambda item: item["index"])
            vectors = [list(item["embedding"]) for item in data]
        except (ValueError, KeyError, TypeError) as e:
            raise PermanentProviderError(self.name, f"respuesta inesperada: {e!r}") from e
        if len(vectors) != len(batch):
            raise PermanentProviderError(
                self.name, f"se pidieron {len(batch)} embeddings y llegaron {len(vectors)}"
            )
        return [self._fit(vector) for vector in vectors]

    def _fit(self, vector: list[float]) -> list[float]:
        """Recorta vectores Matryoshka más largos que `dim`; uno más corto es un error."""
        if len(vector) < self.dim:
            raise PermanentProviderError(
                self.name,
                f"{self.model} devuelve {len(vector)} dimensiones y la base espera {self.dim}",
            )
        return normalize(vector[: self.dim])


def _words(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return [w for w in _WORD.findall(plain) if len(w) > 2 and w not in _STOPWORDS]


class FakeEmbedder:
    """Bolsa de palabras con `hashlib`: textos que comparten palabras quedan cerca.

    No usa `hash()` de Python, que cambia entre procesos.
    """

    model = "fake"

    def __init__(self, dim: int = 768) -> None:
        self.dim = dim

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        for word in _words(text):
            digest = hashlib.sha256(word.encode()).digest()
            vector[int.from_bytes(digest[:4], "big") % self.dim] += 1.0
        if not any(vector):
            vector[0] = 1.0
        return normalize(vector)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


def make_embedder(settings: Settings) -> EmbeddingProvider:
    name = settings.embed_provider
    if name == "fake":
        return FakeEmbedder(settings.embed_dim)
    preset = EMBED_PRESETS[name]
    secret = settings.provider_api_key(name)
    api_key = secret.get_secret_value() if secret else None
    if name == "gemini" and not api_key:
        raise LLMConfigurationError(
            "Falta GEMINI_API_KEY para los embeddings. Agrégala o usa EMBED_PROVIDER=ollama."
        )
    return OpenAICompatibleEmbedder(
        name=name,
        model=settings.gemini_embed_model if name == "gemini" else settings.ollama_embed_model,
        dim=settings.embed_dim,
        preset=preset,
        base_url=settings.provider_base_url(name),
        api_key=api_key,
        timeout_s=settings.provider_timeout_s(name),
        cache=EmbeddingCache(settings.embed_cache_path),
        max_retries=settings.max_retries,
    )


__all__ = [
    "EMBED_PRESETS",
    "EmbedPreset",
    "EmbeddingCache",
    "EmbeddingProvider",
    "FakeEmbedder",
    "OpenAICompatibleEmbedder",
    "make_embedder",
    "normalize",
]
