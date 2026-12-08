"""Explainable keyword, semantic and hybrid filtering.

Semantic vectors are produced by the GigaChat embeddings API
(``ai-sage/Giga-Embeddings-instruct-480M``).  The model is remote, so there is no
local ONNX runtime or downloaded model: a key from ``.env`` and network access
are enough.  Vectors are cached in SQLite by ``server.py``.
"""

from __future__ import annotations

import os
import re
import threading
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Iterable

import numpy as np

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - requirements.txt installs python-dotenv
    load_dotenv = None

BASE_DIR = Path(__file__).resolve().parent
if load_dotenv is not None:
    load_dotenv(BASE_DIR / ".env")

MODEL_NAME = "Giga-Embeddings-instruct-480M"
MODEL_ID = "ai-sage/Giga-Embeddings-instruct-480M"
MODEL_BASE_URL = os.environ.get(
    "GIGACHAT_BASE_URL", "https://foundation-models.api.cloud.ru/v1"
)
MODEL_VERSION = "giga-embeddings-instruct-480m:v1"
MODEL_DIMENSION = 1024
QUERY_INSTRUCTION = "Дан поисковый запрос, найди релевантные новостные статьи"
BATCH_SIZE = 32
REQUEST_TIMEOUT = 60.0


class SemanticModelError(RuntimeError):
    """Raised when the embedding API is not configured or unavailable."""


def clean(value: str) -> str:
    """Normalize text for case-insensitive Russian keyword matching."""

    return unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")



def keyword_evidence(article: dict, rule: dict) -> tuple[bool, list[dict]]:
    """Return whether a keyword rule matches and the fragments that prove it."""

    fields = ["title", "description"] if rule["field"] == "both" else [rule["field"]]
    terms = [
        term.strip()
        for term in (rule.get("keywords") or rule["query"]).split(",")
        if term.strip()
    ]
    evidence = []

    for term in terms:
        pattern = re.compile(r"(?<!\w)" + re.escape(clean(term)) + r"(?!\w)")
        for field in fields:
            original = article.get(field, "") or ""
            found = pattern.search(clean(original))
            if found:
                evidence.append(
                    {
                        "term": term,
                        "field": field,
                        "fragment": original[max(0, found.start() - 45) : found.end() + 75],
                    }
                )
                break

    is_match = bool(evidence) and (
        rule.get("mode", "any") == "any" or len(evidence) == len(terms)
    )
    return is_match, evidence


def api_key() -> str:
    """Return the configured GigaChat key without ever logging it."""

    for name in ("API_KEY", "GIGACHAT_API_KEY"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    raise SemanticModelError(
        "Не задан ключ GigaChat API. Добавьте API_KEY=... в .env рядом с server.py "
        "или экспортируйте переменную окружения API_KEY."
    )


def _normalize(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return (vectors / np.maximum(norms, 1e-12)).astype(np.float32)


class GigaChatEncoder:
    """Small adapter around the OpenAI-compatible GigaChat embeddings API."""

    def __init__(
        self,
        client=None,
        model_id: str = MODEL_ID,
        base_url: str = MODEL_BASE_URL,
        dimension: int = MODEL_DIMENSION,
    ):
        self._client = client
        self._client_lock = threading.Lock()
        self.model_id = model_id
        self.base_url = base_url
        self.dimension = dimension

    @property
    def loaded(self) -> bool:
        return self._client is not None

    def _get_client(self):
        if self._client is not None:
            return self._client
        with self._client_lock:
            if self._client is None:
                try:
                    from openai import OpenAI
                except ImportError as exc:  # pragma: no cover - bad install
                    raise SemanticModelError(
                        "Для семантического поиска нужен пакет openai. "
                        "Запустите ./start.sh для установки requirements.txt."
                    ) from exc
                self._client = OpenAI(
                    api_key=api_key(),
                    base_url=self.base_url,
                    timeout=REQUEST_TIMEOUT,
                )
        return self._client

    def _request(self, texts: list[str]) -> np.ndarray:
        try:
            response = self._get_client().embeddings.create(
                model=self.model_id,
                input=texts,
            )
        except SemanticModelError:
            raise
        except Exception as exc:
            raise SemanticModelError(
                "Не удалось получить embeddings от GigaChat API. "
                "Проверьте ключ, баланс и доступ к foundation-models.api.cloud.ru."
            ) from exc

        data = sorted(response.data, key=lambda item: item.index)
        if len(data) != len(texts):
            raise SemanticModelError("GigaChat API вернул неверное число векторов.")
        vectors = np.asarray([item.embedding for item in data], dtype=np.float32)
        if vectors.ndim != 2 or vectors.shape != (len(texts), self.dimension):
            raise SemanticModelError(
                f"GigaChat API вернул вектор неожиданной размерности: "
                f"ожидалось {self.dimension}."
            )
        return _normalize(vectors)

    def format_query(self, text: str) -> str:
        """Apply the instruction format the model was trained with."""

        return f"Instruct: {QUERY_INSTRUCTION}\nQuery: {text}"

    def encode(self, texts: Iterable[str], kind: str) -> np.ndarray:
        """Encode ``query`` or ``passage`` texts, returning unit vectors."""

        if kind not in ("query", "passage"):
            raise ValueError(f"Неизвестный тип текста: {kind}")
        prepared = list(texts)
        if not prepared:
            return np.empty((0, self.dimension), dtype=np.float32)

        formatted = [
            self.format_query(text) if kind == "query" else text for text in prepared
        ]
        result = np.zeros((len(formatted), self.dimension), dtype=np.float32)
        for start in range(0, len(formatted), BATCH_SIZE):
            batch = formatted[start : start + BATCH_SIZE]
            indexes = [i for i, text in enumerate(batch) if text.strip()]
            if not indexes:
                continue
            vectors = self._request([batch[i] for i in indexes])
            result[start + np.asarray(indexes)] = vectors
        return result

    def embed_query(self, text: str) -> np.ndarray:
        return self.encode([text], "query")[0]

    def embed_passages(self, texts: Iterable[str]) -> np.ndarray:
        return self.encode(texts, "passage")


@lru_cache(maxsize=1)
def encoder() -> GigaChatEncoder:
    """Return the process-wide lazy encoder."""

    return GigaChatEncoder()



def article_text(article: dict) -> str:
    title = (article.get("title") or "").strip()
    description = (article.get("description") or "").strip()
    return f"{title}. {description}".strip(". ")



def semantic_result(
    article: dict,
    rule: dict,
    article_vector: dict[str, np.ndarray] | np.ndarray | None = None,
    query_vector: np.ndarray | None = None,
) -> tuple[bool, dict]:
    """Calculate semantic evidence using already cached vectors when present."""

    fields = ["both"] if rule["field"] == "both" else [rule["field"]]
    model = encoder()
    if query_vector is None:
        query_vector = model.embed_query(rule["query"])

    scores = []
    for field in fields:
        cache_key = field
        if isinstance(article_vector, dict) and cache_key in article_vector:
            field_vector = article_vector[cache_key]
        elif isinstance(article_vector, np.ndarray) and cache_key == "both":
            field_vector = article_vector
        else:
            text = article_text(article) if cache_key == "both" else article.get(field, "")
            field_vector = model.embed_passages([text])[0]
        scores.append((float(np.dot(query_vector, field_vector)), field))

    score, field = max(scores)
    evidence = {
        "kind": "semantic",
        "query": rule["query"],
        "field": field,
        "score": round(score, 4),
        "threshold": rule["threshold"],
        "model": MODEL_NAME,
        "model_version": MODEL_VERSION,
    }
    return score >= rule["threshold"], evidence



def match(
    article: dict,
    rule: dict,
    article_vector: dict[str, np.ndarray] | np.ndarray | None = None,
    query_vector: np.ndarray | None = None,
) -> dict | None:
    """Apply one rule and return an explainable reason, or ``None``."""

    if rule["kind"] == "keyword":
        ok, evidence = keyword_evidence(article, rule)
        if not ok:
            return None
        return {
            "filter": rule["name"],
            "kind": "keyword",
            "query": rule["query"],
            "mode": rule.get("mode", "any"),
            "evidence": evidence,
        }

    if rule["kind"] == "hybrid":
        keyword_ok, evidence = keyword_evidence(article, rule)
        semantic_ok, semantic = semantic_result(
            article, rule, article_vector=article_vector, query_vector=query_vector
        )
        if not keyword_ok or not semantic_ok:
            return None
        return {
            "filter": rule["name"],
            "kind": "hybrid",
            "query": rule["query"],
            "mode": rule.get("mode", "any"),
            "evidence": evidence,
            "score": semantic["score"],
            "threshold": semantic["threshold"],
            "field": semantic["field"],
            "model": semantic["model"],
            "model_version": semantic["model_version"],
        }

    ok, evidence = semantic_result(
        article, rule, article_vector=article_vector, query_vector=query_vector
    )
    return {
        "filter": rule["name"],
        **evidence,
    } if ok else None
