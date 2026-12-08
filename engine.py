"""Explainable keyword, semantic and hybrid filtering.

The semantic engine uses the ONNX export of multilingual-e5-large.  Model
files are downloaded lazily into ``models/multilingual-e5-large`` on the first
semantic request, so a keyword-only installation remains usable offline.
"""

from __future__ import annotations

import hashlib
import re
import ssl
import tempfile
import threading
import unicodedata
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Iterable

import certifi
import numpy as np

MODEL_NAME = "multilingual-e5-large · ONNX"
MODEL_REPOSITORY = "Xenova/multilingual-e5-large"
MODEL_REVISION = "00fc3aeb3dbb95842de2ac1961d33c6319acf57b"
MODEL_VERSION = f"multilingual-e5-large-int8:{MODEL_REVISION[:8]}:v1"
MODEL_DIMENSION = 1024
MAX_LENGTH = 512
BATCH_SIZE = 8
ARTIFACTS = {
    "tokenizer.json": "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626",
    "onnx/model_quantized.onnx": "0a8d65db9a36f810ba5da15249f13145fcdc7890e6656f1fd38cd8b7c4db1fca",
}


class SemanticModelError(RuntimeError):
    """Raised when the ONNX model or its runtime cannot be loaded."""



def file_sha256(path: Path) -> str:
    """Return a SHA-256 digest without loading a large model file into memory."""

    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()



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


class E5Encoder:
    """Small adapter around tokenizer.json and the ONNX E5 encoder."""

    def __init__(self, model_dir: Path):
        self.model_dir = Path(model_dir)
        self._tokenizer = None
        self._session = None
        self._load_lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._session is not None

    def _download(self, relative_path: str) -> Path:
        destination = self.model_dir / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.is_file() and destination.stat().st_size > 0:
            digest = file_sha256(destination)
            if digest != ARTIFACTS[relative_path]:
                raise SemanticModelError(f"Контрольная сумма модели не совпала: {relative_path}")
            return destination

        url = f"https://huggingface.co/{MODEL_REPOSITORY}/resolve/{MODEL_REVISION}/{relative_path}"
        context = ssl.create_default_context(cafile=certifi.where())
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "RSSRadar/2.0", "Accept": "application/octet-stream"},
        )
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=destination.parent, delete=False, suffix=".part"
        ) as temporary:
            temporary_path = Path(temporary.name)
            try:
                with urllib.request.urlopen(request, timeout=120, context=context) as response:
                    while chunk := response.read(1024 * 1024):
                        temporary.write(chunk)
                temporary.flush()
                digest = file_sha256(temporary_path)
                if digest != ARTIFACTS[relative_path]:
                    raise SemanticModelError(f"Контрольная сумма модели не совпала: {relative_path}")
                temporary_path.replace(destination)
            except Exception:
                temporary_path.unlink(missing_ok=True)
                raise
        return destination

    def _load(self) -> None:
        with self._load_lock:
            if not self.loaded:
                self._load_artifacts()

    def _load_artifacts(self) -> None:
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:  # pragma: no cover - exercised on bad installs
            raise SemanticModelError(
                "Для семантического поиска нужны зависимости onnxruntime и tokenizers. "
                "Запустите ./start.sh для установки requirements.txt."
            ) from exc

        try:
            tokenizer_path = self._download("tokenizer.json")
            model_path = self._download("onnx/model_quantized.onnx")
            tokenizer = Tokenizer.from_file(str(tokenizer_path))
            tokenizer.enable_truncation(max_length=MAX_LENGTH)
            self._tokenizer = tokenizer
            self._session = ort.InferenceSession(
                str(model_path), providers=["CPUExecutionProvider"]
            )
        except Exception as exc:
            self._tokenizer = None
            self._session = None
            raise SemanticModelError(
                "Не удалось загрузить multilingual-e5-large (ONNX). "
                "Проверьте доступ к Hugging Face и перезапустите сервер."
            ) from exc

    @staticmethod
    def _mean_pool(output: np.ndarray, attention_mask: np.ndarray) -> np.ndarray:
        if output.ndim == 2:
            vectors = output.astype(np.float32)
        else:
            mask = attention_mask[..., None].astype(np.float32)
            vectors = (output.astype(np.float32) * mask).sum(axis=1)
            vectors /= np.maximum(mask.sum(axis=1), 1e-9)
        vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)
        return vectors.astype(np.float32)

    def encode(self, texts: Iterable[str], prefix: str) -> np.ndarray:
        """Encode texts with E5's ``query:`` or ``passage:`` prefix."""

        self._load()
        prepared = list(texts)
        if not prepared:
            return np.empty((0, MODEL_DIMENSION), dtype=np.float32)
        if len(prepared) > BATCH_SIZE:
            return np.concatenate(
                [
                    self.encode(prepared[start : start + BATCH_SIZE], prefix)
                    for start in range(0, len(prepared), BATCH_SIZE)
                ],
                axis=0,
            )
        prepared = [f"{prefix}: {text}" for text in prepared]

        encodings = [self._tokenizer.encode(text) for text in prepared]
        width = max(len(item.ids) for item in encodings)
        input_ids = np.zeros((len(encodings), width), dtype=np.int64)
        attention_mask = np.zeros((len(encodings), width), dtype=np.int64)
        token_type_ids = np.zeros((len(encodings), width), dtype=np.int64)
        for row, encoding in enumerate(encodings):
            length = len(encoding.ids)
            input_ids[row, :length] = encoding.ids
            attention_mask[row, :length] = encoding.attention_mask
            if encoding.type_ids:
                token_type_ids[row, :length] = encoding.type_ids

        available_inputs = {item.name for item in self._session.get_inputs()}
        inputs = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        if "token_type_ids" in available_inputs:
            inputs["token_type_ids"] = token_type_ids
        output = self._session.run(None, inputs)[0]
        return self._mean_pool(output, attention_mask)

    def embed_query(self, text: str) -> np.ndarray:
        return self.encode([text], "query")[0]

    def embed_passages(self, texts: Iterable[str]) -> np.ndarray:
        return self.encode(texts, "passage")


@lru_cache(maxsize=1)
def encoder(model_dir: str | None = None) -> E5Encoder:
    """Return the process-wide lazy encoder."""

    base = Path(model_dir or Path(__file__).resolve().parent / "models" / "multilingual-e5-large")
    return E5Encoder(base)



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
