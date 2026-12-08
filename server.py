"""Local RSS/Atom aggregator with keyword, semantic and hybrid filters.

There is deliberately no authentication layer.  A local installation selects a
profile by its numeric id; profiles are a UX feature for demonstrating
independent subscriptions and rules, not an access-control boundary.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import html
import ipaddress
import json
import math
import os
import re
import socket
import sqlite3
import ssl
import threading
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from email.utils import formatdate, parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer

import numpy as np

try:
    import certifi
except ImportError:  # pragma: no cover - requirements.txt installs certifi
    certifi = None

from engine import (
    MODEL_DIMENSION,
    MODEL_NAME,
    MODEL_VERSION,
    SemanticModelError,
    article_text,
    encoder,
    match,
)

BASE = Path(__file__).resolve().parent
DB = Path(os.environ.get("RADAR_DB", BASE / "radar.sqlite3"))
LOCK = threading.Lock()
BUILTIN_LOCK = threading.RLock()
REFRESH_REQUESTED = threading.Event()
MAX_FEED_BYTES = 2_000_000
MAX_REQUEST_BYTES = 100_000
SEMANTIC_KINDS = ("semantic", "hybrid")
DEFAULT_THRESHOLDS = {"semantic": 0.21, "hybrid": 0.21}
# Version string written by the previous multilingual-e5 build.  It is kept only
# as a data label so legacy per-article vectors migrate without being mistaken
# for GigaChat vectors.
LEGACY_E5_MODEL_VERSION = "multilingual-e5-large-int8:00fc3aeb:v1"
EMBEDDING_LOCK = threading.Lock()

DEFAULT_SOURCES = (
    ("https://ria.ru/export/rss2/archive/index.xml", "РИА Новости"),
    ("https://tass.ru/rss/v2.xml", "ТАСС"),
    ("https://www.kommersant.ru/RSS/news.xml", "Коммерсантъ"),
    ("https://rssexport.rbc.ru/rbcnews/news/30/full.rss", "РБК"),
    ("https://www.interfax.ru/rss.asp", "Интерфакс"),
)


class APIError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message



@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(DB, timeout=30)) as connection, connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        yield connection



def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}



def _add_column(connection: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    if column not in _columns(connection, table):
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")



def init() -> None:
    """Create the schema and seed default Russian sources.

    A fresh local database is created on first launch.  Legacy databases with
    per-article embedding columns or ``filter_embeddings`` are migrated into
    the shared ``embeddings`` table in place.
    """

    with db() as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        if _columns(connection, "users") - {"id", "name"}:
            raise SystemExit(
                "Несовместимая схема профилей. Сохраните старую БД отдельно "
                "и укажите новый путь через RADAR_DB."
            )
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users(
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE
            );
            CREATE TABLE IF NOT EXISTS sources(
                id INTEGER PRIMARY KEY,
                url TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                error TEXT,
                checked TEXT,
                is_default INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS subscriptions(
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                source_id INTEGER REFERENCES sources(id) ON DELETE CASCADE,
                PRIMARY KEY(user_id, source_id)
            );
            CREATE TABLE IF NOT EXISTS filters(
                id INTEGER PRIMARY KEY,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                kind TEXT NOT NULL,
                query TEXT NOT NULL,
                keywords TEXT,
                field TEXT NOT NULL,
                mode TEXT NOT NULL,
                threshold REAL NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS articles(
                id INTEGER PRIMARY KEY,
                source_id INTEGER REFERENCES sources(id) ON DELETE CASCADE,
                guid TEXT,
                title TEXT,
                description TEXT,
                link TEXT,
                published TEXT,
                UNIQUE(source_id, guid)
            );
            CREATE TABLE IF NOT EXISTS posts(
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                published TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS embeddings(
                id INTEGER PRIMARY KEY,
                key TEXT NOT NULL,
                model_name TEXT NOT NULL,
                vector BLOB NOT NULL,
                dimension INTEGER NOT NULL,
                UNIQUE(key, model_name)
            );
            """
        )
        _add_column(connection, "sources", "is_default", "INTEGER NOT NULL DEFAULT 0")
        _add_column(connection, "filters", "keywords", "TEXT")
        _migrate_legacy_embeddings(connection)

        connection.execute(
            "INSERT OR IGNORE INTO sources(id,url,name,is_default) "
            "VALUES(1,'internal:test','Тестовый канал',0)"
        )
        connection.execute(
            "UPDATE sources SET name='Тестовый канал' WHERE url='internal:test'"
        )
        for url, name in DEFAULT_SOURCES:
            connection.execute(
                "INSERT OR IGNORE INTO sources(url,name,is_default) VALUES(?,?,1)",
                (url, name),
            )
            connection.execute(
                "UPDATE sources SET is_default=1,name=? WHERE url=?",
                (name, url),
            )

        if not connection.execute("SELECT 1 FROM posts LIMIT 1").fetchone():
            for title, description in (
                (
                    "Нейросеть помогает врачам анализировать снимки",
                    "Исследователи обучили модель распознавать изменения на медицинских изображениях.",
                ),
                (
                    "На орбиту выведен исследовательский спутник",
                    "Ракета доставила новый аппарат для наблюдения за Землей.",
                ),
                (
                    "Городской футбольный турнир завершился",
                    "Команда университета выиграла финальный матч.",
                ),
            ):
                connection.execute(
                    "INSERT INTO posts(title,description,published) VALUES(?,?,?)",
                    (title, description, now()),
                )



def now() -> str:
    return datetime.now(timezone.utc).isoformat()



def normalize_date(value) -> str:
    """Return an ISO-8601 UTC value so database and in-memory sorting agree."""

    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return now()
        parsed = None
        iso_text = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        try:
            parsed = datetime.fromisoformat(iso_text)
        except (TypeError, ValueError):
            try:
                parsed = parsedate_to_datetime(text)
            except (TypeError, ValueError, OverflowError):
                return now()
    else:
        return now()
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()



def date_sort_key(value) -> float:
    try:
        return datetime.fromisoformat(normalize_date(value)).timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0



def plain(value: str) -> str:
    return html.unescape(re.sub(r"<[^>]*>", " ", value or "")).strip()[:30000]



def _safe_http_link(value: str, source_url: str | None = None) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if not value:
        return ""
    try:
        candidate = urllib.parse.urljoin(source_url, value) if source_url else value
        parsed = urllib.parse.urlsplit(candidate)
        if parsed.scheme.casefold() not in ("http", "https") or not parsed.hostname:
            return ""
        if parsed.username is not None or parsed.password is not None:
            return ""
        parsed.port
        return urllib.parse.urlunsplit(parsed)
    except (TypeError, ValueError):
        return ""



def parse_feed(raw: bytes, source_url: str | None = None) -> list[dict]:
    """Parse a bounded RSS/Atom document into normalized article dictionaries."""

    if isinstance(raw, (bytearray, memoryview)):
        raw = bytes(raw)
    if not isinstance(raw, bytes):
        raise ValueError("XML должен быть в байтах")
    if len(raw) > MAX_FEED_BYTES:
        raise ValueError("Лента превышает 2 МБ")
    upper = raw.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise ValueError("DTD и XML entities запрещены")
    try:
        root = ET.fromstring(raw, parser=ET.XMLParser())
    except ET.ParseError as exc:
        raise ValueError("Некорректный XML") from exc

    def local(element) -> str:
        return element.tag.rsplit("}", 1)[-1].casefold() if isinstance(element.tag, str) else ""

    if local(root) not in ("rss", "rdf", "feed"):
        raise ValueError("Источник не является RSS или Atom")

    def value(element, *names: str) -> str:
        wanted = {name.casefold() for name in names}
        return next(
            ("".join(child.itertext()) for child in element if local(child) in wanted),
            "",
        ).strip()

    articles = []
    for item in root.iter():
        if local(item) not in ("item", "entry"):
            continue
        link_candidate = ""
        for child in item:
            if local(child) != "link":
                continue
            relation = (child.get("rel") or "alternate").casefold()
            candidate = (child.get("href") or child.text or "").strip()
            if candidate and relation == "alternate":
                link_candidate = candidate
                break
        link = _safe_http_link(link_candidate or value(item, "link"), source_url)
        title = plain(value(item, "title")) or "Без заголовка"
        description = plain(value(item, "description", "summary", "content", "encoded"))
        published = normalize_date(value(item, "pubDate", "published", "updated", "date"))
        guid = (
            value(item, "guid", "id")
            or link
            or hashlib.sha256((title + "\x00" + description).encode()).hexdigest()
        )
        articles.append(
            {
                "guid": guid[:2000],
                "title": title[:1000],
                "description": description,
                "link": link[:10000],
                "published": published,
            }
        )
    return articles[:500]



def validate_url(url: str) -> None:
    """Validate a feed URL and reject DNS results that are not publicly routable."""

    if not isinstance(url, str):
        raise ValueError("Нужен публичный HTTP(S) URL RSS/Atom")
    try:
        parsed = urllib.parse.urlsplit(url)
        scheme = parsed.scheme.casefold()
        host = parsed.hostname
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise ValueError("Некорректный URL RSS/Atom") from exc
    if scheme not in ("http", "https") or not host or parsed.username or parsed.password:
        raise ValueError("Нужен публичный HTTP(S) URL RSS/Atom")
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, ValueError) as exc:
        raise ValueError("Не удалось проверить DNS-адрес источника") from exc
    if not addresses:
        raise ValueError("У источника нет DNS-адресов")
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address[4][0].split("%", 1)[0])
        except (ValueError, IndexError) as exc:
            raise ValueError("Некорректный DNS-адрес источника") from exc
        if not ip.is_global:
            raise ValueError(
                "Локальные и служебные адреса запрещены; используйте встроенный тестовый канал"
            )


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(request, file, code, message, headers, newurl)



def rss() -> bytes:
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root, "channel")
    for tag, value in (
        ("title", "Radar · тестовый RSS"),
        ("description", "Статьи, опубликованные из интерфейса"),
        ("link", "http://localhost:8765/"),
    ):
        ET.SubElement(channel, tag).text = value
    with db() as connection:
        posts = connection.execute("SELECT * FROM posts ORDER BY id DESC LIMIT 500").fetchall()
    for post in posts:
        item = ET.SubElement(channel, "item")
        for tag, value in (
            ("title", post["title"]),
            ("description", post["description"]),
            ("guid", "radar-post-" + str(post["id"])),
            ("pubDate", formatdate(date_sort_key(post["published"]), usegmt=True)),
        ):
            ET.SubElement(item, tag).text = value
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)



def _fetch_source(source: dict) -> list[dict]:
    source_url = source["url"]
    if source_url == "internal:test":
        return parse_feed(rss())
    validate_url(source_url)
    request = urllib.request.Request(
        source_url,
        headers={
            "User-Agent": "RSSRadar/2.0",
            "Accept": "application/rss+xml,application/atom+xml,application/xml,text/xml",
        },
    )
    context = ssl.create_default_context(cafile=certifi.where() if certifi else None)
    opener = urllib.request.build_opener(
        Redirect, urllib.request.HTTPSHandler(context=context)
    )
    with opener.open(request, timeout=12) as response:
        raw = response.read(MAX_FEED_BYTES + 1)
    if len(raw) > MAX_FEED_BYTES:
        raise ValueError("Лента превышает 2 МБ")
    return parse_feed(raw, source_url=source_url)



def _refresh_source(source: dict) -> bool:
    try:
        articles = _fetch_source(source)
        with db() as connection:
            for article in articles:
                connection.execute(
                    """
                    INSERT INTO articles(source_id,guid,title,description,link,published)
                    VALUES(?,?,?,?,?,?)
                    ON CONFLICT(source_id,guid) DO UPDATE SET
                        title=excluded.title,
                        description=excluded.description,
                        link=excluded.link,
                        published=excluded.published
                    """,
                    (
                        source["id"],
                        article["guid"],
                        article["title"],
                        article["description"],
                        article["link"],
                        article["published"],
                    ),
                )
            connection.execute(
                "UPDATE sources SET checked=?,error=NULL WHERE id=?",
                (now(), source["id"]),
            )
        return True
    except Exception as exc:
        try:
            with db() as connection:
                connection.execute(
                    "UPDATE sources SET checked=?,error=? WHERE id=?",
                    (now(), str(exc)[:300], source["id"]),
                )
        except sqlite3.DatabaseError:
            pass
        return False



def refresh_source(source: dict) -> bool:
    lock = BUILTIN_LOCK if source["url"] == "internal:test" else LOCK
    with lock:
        return _refresh_source(source)



def _subscribed_sources() -> list[dict]:
    with db() as connection:
        return [
            dict(row)
            for row in connection.execute(
                """
                SELECT DISTINCT s.*
                FROM sources s
                JOIN subscriptions sub ON sub.source_id=s.id
                """
            ).fetchall()
        ]



def refresh() -> bool:
    """Refresh all sources that have at least one profile subscription."""

    with LOCK:
        sources = _subscribed_sources()
        builtin = [source for source in sources if source["url"] == "internal:test"]
        external = [source for source in sources if source["url"] != "internal:test"]
        for source in builtin:
            refresh_source(source)
        if external:
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(6, len(external))
            ) as pool:
                list(pool.map(_refresh_source, external))
    return True



def worker() -> None:
    while True:
        REFRESH_REQUESTED.clear()
        refresh()
        REFRESH_REQUESTED.wait(30)



def vector_blob(vector: np.ndarray) -> bytes:
    return vector.astype("<f4", copy=False).tobytes()


def blob_vector(value: bytes | None) -> np.ndarray | None:
    if not value or len(value) != MODEL_DIMENSION * 4:
        return None
    return np.frombuffer(value, dtype="<f4")



LEGACY_EMBEDDING_COLUMNS = (
    "embedding_title",
    "embedding_description",
    "embedding_both",
    "embedding_model",
)



def embedding_key(prefix: str, text: str) -> str:
    """Return the content-addressed key used for query and passage vectors."""

    return f"{prefix}: {text}"



def get_embedding(
    connection: sqlite3.Connection,
    key: str,
    model_name: str = MODEL_VERSION,
) -> np.ndarray | None:
    row = connection.execute(
        "SELECT vector,dimension FROM embeddings WHERE key=? AND model_name=?",
        (key, model_name),
    ).fetchone()
    if not row or row["dimension"] != MODEL_DIMENSION:
        return None
    return blob_vector(row["vector"])



def put_embedding(
    connection: sqlite3.Connection,
    key: str,
    vector: np.ndarray,
    model_name: str = MODEL_VERSION,
) -> None:
    connection.execute(
        """INSERT INTO embeddings(key,model_name,vector,dimension) VALUES(?,?,?,?)
           ON CONFLICT(key,model_name) DO UPDATE SET
               vector=excluded.vector,dimension=excluded.dimension""",
        (key, model_name, vector_blob(vector), MODEL_DIMENSION),
    )



def _migrate_legacy_embeddings(connection: sqlite3.Connection) -> None:
    """Move legacy article/filter vectors into ``embeddings`` and drop old storage.

    The migration is idempotent: once the legacy columns and table are gone,
    subsequent calls do nothing.  Keys are rebuilt from the current texts, which
    is safe because the previous code invalidated vectors whenever a text
    changed.
    """

    columns = _columns(connection, "articles")
    if "embedding_model" in columns:
        fields = [
            field
            for field in ("title", "description", "both")
            if f"embedding_{field}" in columns
        ]
        selected = ", ".join(
            ["id", "title", "description", "embedding_model"]
            + [f"embedding_{field}" for field in fields]
        )
        rows = connection.execute(f"SELECT {selected} FROM articles").fetchall()
        for row in rows:
            # Preserve the model that actually produced these vectors.  Legacy
            # rows came from multilingual-e5; the new build must never relabel
            # them as its own GigaChat vectors.
            model_name = row["embedding_model"] or LEGACY_E5_MODEL_VERSION
            texts = {
                "title": row["title"] or "",
                "description": row["description"] or "",
                "both": article_text(dict(row)),
            }
            for field in fields:
                vector = row[f"embedding_{field}"]
                if vector and len(vector) == MODEL_DIMENSION * 4:
                    connection.execute(
                        """INSERT OR IGNORE INTO embeddings(key,model_name,vector,dimension)
                           VALUES(?,?,?,?)""",
                        (
                            embedding_key("passage", texts[field]),
                            model_name,
                            vector,
                            MODEL_DIMENSION,
                        ),
                    )
        for column in LEGACY_EMBEDDING_COLUMNS:
            if column in _columns(connection, "articles"):
                connection.execute(f"ALTER TABLE articles DROP COLUMN {column}")

    legacy_filters = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='filter_embeddings'"
    ).fetchone()
    if legacy_filters:
        rows = connection.execute(
            """SELECT filters.query AS query,filter_embeddings.vector AS vector,
                      filter_embeddings.model AS model
               FROM filter_embeddings
               JOIN filters ON filters.id=filter_embeddings.filter_id
               WHERE filter_embeddings.dimension=?
                 AND length(filter_embeddings.vector)=?""",
            (MODEL_DIMENSION, MODEL_DIMENSION * 4),
        ).fetchall()
        for row in rows:
            connection.execute(
                """INSERT OR IGNORE INTO embeddings(key,model_name,vector,dimension)
                   VALUES(?,?,?,?)""",
                (
                    embedding_key("query", row["query"]),
                    row["model"] or LEGACY_E5_MODEL_VERSION,
                    row["vector"],
                    MODEL_DIMENSION,
                ),
            )
        connection.execute("DROP TABLE filter_embeddings")



def _article_field_text(row, field: str) -> str:
    if field == "both":
        return article_text(dict(row))
    return row[field] or ""



def ensure_semantic_cache(rows, rules):
    """Fill the shared vector cache and return vectors keyed by article/filter id."""

    semantic_rules = [
        rule for rule in rules if rule["enabled"] and rule["kind"] in SEMANTIC_KINDS
    ]
    if not semantic_rules or not rows:
        return {}, {}

    query_vectors = {}
    article_vectors = {}
    missing_queries = {}
    missing_articles = {}
    required_fields = {rule["field"] for rule in semantic_rules}

    with db() as connection:
        for rule in semantic_rules:
            key = embedding_key("query", rule["query"])
            vector = get_embedding(connection, key)
            if vector is None:
                missing_queries.setdefault(key, rule["query"])
            else:
                query_vectors[rule["id"]] = vector

        for row in rows:
            vectors = {}
            for field in required_fields:
                key = embedding_key("passage", _article_field_text(row, field))
                vector = get_embedding(connection, key)
                if vector is None:
                    missing_articles.setdefault(key, _article_field_text(row, field))
                vectors[field] = vector
            article_vectors[row["id"]] = vectors

    computed_queries = {}
    computed_articles = {}
    if missing_queries or missing_articles:
        # The remote API is shared and billable.  Serialize cache misses and
        # re-check the database so concurrent state requests do not embed the
        # same text twice.
        with EMBEDDING_LOCK:
            with db() as connection:
                for key in list(missing_queries):
                    vector = get_embedding(connection, key)
                    if vector is not None:
                        computed_queries[key] = vector
                        del missing_queries[key]
                for key in list(missing_articles):
                    vector = get_embedding(connection, key)
                    if vector is not None:
                        computed_articles[key] = vector
                        del missing_articles[key]

            if missing_queries:
                keys = list(missing_queries)
                vectors = encoder().encode(
                    [missing_queries[key] for key in keys], "query"
                )
                with db() as connection:
                    for key, vector in zip(keys, vectors):
                        put_embedding(connection, key, vector)
                        computed_queries[key] = vector

            if missing_articles:
                keys = list(missing_articles)
                vectors = encoder().embed_passages(
                    [missing_articles[key] for key in keys]
                )
                with db() as connection:
                    for key, vector in zip(keys, vectors):
                        put_embedding(connection, key, vector)
                        computed_articles[key] = vector

    for rule in semantic_rules:
        key = embedding_key("query", rule["query"])
        if key in computed_queries:
            query_vectors[rule["id"]] = computed_queries[key]

    for row in rows:
        vectors = article_vectors[row["id"]]
        for field in required_fields:
            if vectors[field] is None:
                key = embedding_key("passage", _article_field_text(row, field))
                vectors[field] = computed_articles.get(key)

    return article_vectors, query_vectors


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(
        self,
        status: int,
        data,
        content_type: str = "application/json; charset=utf-8",
    ) -> None:
        raw = (
            json.dumps(data, ensure_ascii=False).encode()
            if content_type.startswith("application/json")
            else data
        )
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(raw)

    def _json_body(self) -> dict:
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except (TypeError, ValueError) as exc:
            raise APIError(400, "Некорректная длина запроса") from exc
        if size < 0 or size > MAX_REQUEST_BYTES:
            raise APIError(400, "Слишком большой запрос")
        try:
            payload = json.loads(self.rfile.read(size) or b"{}")
        except (TypeError, ValueError) as exc:
            raise APIError(400, "Некорректный JSON") from exc
        if not isinstance(payload, dict):
            raise APIError(400, "Тело запроса должно быть JSON-объектом")
        return payload

    def _same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        try:
            parsed = urllib.parse.urlsplit(origin)
            return (
                parsed.scheme in ("http", "https")
                and parsed.netloc.casefold() == self.headers.get("Host", "").casefold()
            )
        except ValueError:
            return False

    @staticmethod
    def _text(data: dict, key: str, limit: int, required: bool = True):
        if key not in data:
            if required:
                raise APIError(400, f"Заполните поле {key} (до {limit} символов)")
            return None
        value = data[key]
        if not isinstance(value, str):
            raise APIError(400, f"Поле {key} должно быть строкой")
        value = value.strip()
        if required and not value:
            raise APIError(400, f"Заполните поле {key} (до {limit} символов)")
        if len(value) > limit:
            raise APIError(400, f"Поле {key} должно быть не длиннее {limit} символов")
        return value

    @staticmethod
    def _id(data: dict, key: str = "id") -> int:
        value = data.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise APIError(400, f"Поле {key} должно быть положительным целым числом")
        return value

    @staticmethod
    def _threshold(data: dict, kind: str, required: bool = False) -> float:
        if "threshold" not in data:
            if required:
                raise APIError(400, "Заполните поле threshold")
            return DEFAULT_THRESHOLDS.get(kind, 0.70)
        value = data["threshold"]
        if isinstance(value, bool):
            raise APIError(400, "Порог должен быть числом")
        try:
            value = float(str(value).strip())
        except (TypeError, ValueError) as exc:
            raise APIError(400, "Порог должен быть числом") from exc
        if not math.isfinite(value) or not 0.1 <= value <= 1:
            raise APIError(400, "Порог должен быть в диапазоне 0.1–1")
        return value

    @classmethod
    def _filter_values(cls, data: dict, edit: bool = False) -> dict:
        name = cls._text(data, "name", 80)
        query = cls._text(data, "query", 500)
        kind = data.get("kind")
        if not isinstance(kind, str) or kind not in ("keyword", "semantic", "hybrid"):
            raise APIError(400, "Некорректный тип фильтра")

        field = data.get("field", "both")
        mode = data.get("mode", "any")
        if edit and "field" not in data:
            raise APIError(400, "Заполните поле field")
        if field not in ("both", "title", "description"):
            raise APIError(400, "Некорректное значение field")
        if mode not in ("all", "any"):
            raise APIError(400, "Некорректное значение mode")
        keywords = cls._text(data, "keywords", 500) if kind == "hybrid" else None
        terms = keywords if kind == "hybrid" else query
        if kind in ("keyword", "hybrid") and not any(
            part.strip() for part in terms.split(",")
        ):
            raise APIError(400, "Введите хотя бы одно ключевое слово")
        result = {
            "name": name,
            "kind": kind,
            "query": query,
            "keywords": keywords,
            "field": field,
            "mode": mode,
            "threshold": cls._threshold(data, kind, required=edit),
        }
        if "enabled" in data:
            enabled = data["enabled"]
            if isinstance(enabled, bool):
                result["enabled"] = int(enabled)
            elif isinstance(enabled, int) and enabled in (0, 1):
                result["enabled"] = enabled
            else:
                raise APIError(400, "Поле enabled должно быть boolean")
        return result

    @staticmethod
    def _internal_url_for_request(url: str, host_header: str) -> str:
        if url == "internal:test":
            return url
        try:
            parsed = urllib.parse.urlsplit(url)
            host = urllib.parse.urlsplit("//" + host_header)
            if (
                parsed.scheme.casefold() in ("http", "https")
                and parsed.path == "/test-feed.xml"
                and not parsed.query
                and not parsed.fragment
                and parsed.username is None
                and parsed.password is None
                and parsed.hostname
                and host.hostname
                and parsed.hostname.casefold() == host.hostname.casefold()
            ):
                parsed_port = parsed.port or (443 if parsed.scheme.casefold() == "https" else 80)
                host_port = host.port or (443 if parsed.scheme.casefold() == "https" else 80)
                if parsed_port == host_port:
                    return "internal:test"
        except (TypeError, ValueError):
            pass
        return url

    def _requested_user_id(self, data: dict | None = None) -> int | None:
        if data is not None and "user_id" in data:
            value = data["user_id"]
        else:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            value = query.get("user_id", [None])[0]
        if value in (None, ""):
            return None
        try:
            value = int(value)
        except (TypeError, ValueError) as exc:
            raise APIError(400, "Выберите корректного пользователя") from exc
        if value < 1:
            raise APIError(400, "Выберите корректного пользователя")
        return value

    def _user(self, connection: sqlite3.Connection, data: dict | None = None):
        user_id = self._requested_user_id(data)
        if user_id is None:
            users = connection.execute("SELECT * FROM users ORDER BY id").fetchall()
            if len(users) == 1:
                return users[0]
            return None
        return connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()

    def _require_user(self, connection: sqlite3.Connection, data: dict):
        user = self._user(connection, data)
        if not user:
            raise APIError(400, "Сначала выберите пользователя")
        return user

    def _state(self, user) -> dict:
        with db() as connection:
            users = [dict(row) for row in connection.execute("SELECT id,name FROM users ORDER BY id")]
            if not user:
                return {"user": None, "users": users}
            rules = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM filters WHERE user_id=? ORDER BY id DESC",
                    (user["id"],),
                )
            ]
            sources = [
                dict(row)
                for row in connection.execute(
                    """
                    SELECT s.*,COUNT(a.id) AS article_count
                    FROM sources s
                    JOIN subscriptions sub ON s.id=sub.source_id
                    LEFT JOIN articles a ON a.source_id=s.id
                    WHERE sub.user_id=?
                    GROUP BY s.id
                    ORDER BY s.is_default DESC,s.id
                    """,
                    (user["id"],),
                )
            ]
            available_sources = [
                dict(row)
                for row in connection.execute(
                    """
                    SELECT s.id,s.url,s.name,s.is_default
                    FROM sources s
                    WHERE (s.is_default=1 OR s.url='internal:test') AND NOT EXISTS (
                        SELECT 1 FROM subscriptions sub
                        WHERE sub.source_id=s.id AND sub.user_id=?
                    )
                    ORDER BY s.is_default DESC,s.id
                    """,
                    (user["id"],),
                )
            ]
            rows = list(
                connection.execute(
                    """
                    SELECT a.*,s.name AS source
                    FROM articles a
                    JOIN sources s ON a.source_id=s.id
                    JOIN subscriptions sub ON sub.source_id=s.id
                    WHERE sub.user_id=?
                    ORDER BY published DESC, a.id DESC LIMIT 1000
                    """,
                    (user["id"],),
                )
            )
        semantic_error = None
        try:
            article_vectors, query_vectors = ensure_semantic_cache(rows, rules)
        except SemanticModelError as exc:
            article_vectors, query_vectors = {}, {}
            semantic_error = str(exc)
        items = []
        for row in rows:
            article = {
                key: row[key]
                for key in ("id", "source_id", "title", "description", "link", "published", "source")
            }
            article["published"] = normalize_date(article["published"])
            reasons = []
            for rule in rules:
                if not rule["enabled"] or (
                    semantic_error and rule["kind"] in SEMANTIC_KINDS
                ):
                    continue
                reason = match(
                    article,
                    rule,
                    article_vector=article_vectors.get(row["id"]),
                    query_vector=query_vectors.get(rule["id"]),
                )
                if reason:
                    reason["filter_id"] = rule["id"]
                    reasons.append(reason)
            if reasons:
                article["reasons"] = reasons
                items.append(article)

        return {
            "user": {"id": user["id"], "name": user["name"]},
            "users": users,
            "filters": rules,
            "sources": sources,
            "available_sources": available_sources,
            "articles": items,
            "scanned": len(rows),
            "refreshing": LOCK.locked() or REFRESH_REQUESTED.is_set(),
            "semantic_error": semantic_error,
            "thresholds": DEFAULT_THRESHOLDS,
            "model": {
                "name": MODEL_NAME,
                "runtime": "GigaChat API",
                "cache": "SQLite: embeddings(key, model_name)",
                "version": MODEL_VERSION,
            },
        }

    def do_GET(self):
        try:
            path = urllib.parse.urlsplit(self.path).path
            if path == "/test-feed.xml":
                return self.send(200, rss(), "application/rss+xml; charset=utf-8")
            if path == "/api/users":
                with db() as connection:
                    return self.send(
                        200,
                        {
                            "users": [dict(row) for row in connection.execute("SELECT id,name FROM users ORDER BY id")],
                            "thresholds": DEFAULT_THRESHOLDS,
                        },
                    )
            if path == "/api/state":
                with db() as connection:
                    user = self._user(connection)
                return self.send(200, self._state(user))

            files = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/style.css": ("style.css", "text/css; charset=utf-8"),
                "/presentation": ("presentation.html", "text/html; charset=utf-8"),
                "/presentation.js": ("presentation.js", "text/javascript; charset=utf-8"),
                "/brand.svg": ("brand.svg", "image/svg+xml"),
            }
            if path in files:
                filename, content_type = files[path]
                file_path = BASE / "static" / filename
                if not file_path.is_file():
                    return self.send(404, {"error": "Не найдено"})
                return self.send(200, file_path.read_bytes(), content_type)
            return self.send(404, {"error": "Не найдено"})
        except SemanticModelError as exc:
            return self.send(503, {"error": str(exc)})
        except APIError as exc:
            return self.send(exc.status, {"error": exc.message})
        except Exception:
            return self.send(500, {"error": "Внутренняя ошибка сервера"})

    def do_POST(self):
        try:
            if not self._same_origin():
                return self.send(403, {"error": "Недопустимый источник запроса"})
            path = urllib.parse.urlsplit(self.path).path
            data = self._json_body()

            if path == "/api/users":
                name = self._text(data, "name", 60)
                try:
                    with db() as connection:
                        cursor = connection.execute("INSERT INTO users(name) VALUES(?)", (name,))
                        user_id = cursor.lastrowid
                        connection.execute(
                            """
                            INSERT INTO subscriptions(user_id,source_id)
                            SELECT ?,id FROM sources WHERE is_default=1 OR url='internal:test'
                            """,
                            (user_id,),
                        )
                except sqlite3.IntegrityError as exc:
                    raise APIError(409, "Пользователь с таким именем уже существует") from exc
                REFRESH_REQUESTED.set()
                return self.send(201, {"user": {"id": user_id, "name": name}})

            with db() as connection:
                user = self._require_user(connection, data)
            user_id = user["id"]

            if path == "/api/filters":
                values = self._filter_values(data)
                with db() as connection:
                    cursor = connection.execute(
                        """
                        INSERT INTO filters(user_id,name,kind,query,keywords,field,mode,threshold)
                        VALUES(?,?,?,?,?,?,?,?)
                        """,
                        (
                            user_id,
                            values["name"],
                            values["kind"],
                            values["query"],
                            values["keywords"],
                            values["field"],
                            values["mode"],
                            values["threshold"],
                        ),
                    )
                return self.send(200, {"ok": True, "id": cursor.lastrowid})

            if path == "/api/filter/edit":
                filter_id = self._id(data)
                values = self._filter_values(data, edit=True)
                with db() as connection:
                    exists = connection.execute(
                        "SELECT 1 FROM filters WHERE id=? AND user_id=?",
                        (filter_id, user_id),
                    ).fetchone()
                    if exists:
                        columns = (
                            values["name"],
                            values["kind"],
                            values["query"],
                            values["keywords"],
                            values["field"],
                            values["mode"],
                            values["threshold"],
                            filter_id,
                            user_id,
                        )
                        if "enabled" in values:
                            connection.execute(
                                """
                                UPDATE filters SET name=?,kind=?,query=?,keywords=?,field=?,mode=?,threshold=?,enabled=?
                                WHERE id=? AND user_id=?
                                """,
                                columns[:-2] + (values["enabled"],) + columns[-2:],
                            )
                        else:
                            connection.execute(
                                """
                                UPDATE filters SET name=?,kind=?,query=?,keywords=?,field=?,mode=?,threshold=?
                                WHERE id=? AND user_id=?
                                """,
                                columns,
                            )
                return self.send(200, {"ok": True})

            if path == "/api/filter/delete":
                filter_id = self._id(data)
                with db() as connection:
                    connection.execute(
                        "DELETE FROM filters WHERE id=? AND user_id=?", (filter_id, user_id)
                    )
                return self.send(200, {"ok": True})

            if path == "/api/filter/toggle":
                filter_id = self._id(data)
                with db() as connection:
                    connection.execute(
                        "UPDATE filters SET enabled=1-enabled WHERE id=? AND user_id=?",
                        (filter_id, user_id),
                    )
                return self.send(200, {"ok": True})

            if path == "/api/sources":
                url = self._text(data, "url", 2000)
                source_url = self._internal_url_for_request(url, self.headers.get("Host", ""))
                if source_url != "internal:test":
                    validate_url(source_url)
                supplied_name = self._text(data, "name", 100, required=False)
                source_name = supplied_name or (
                    "Тестовый канал"
                    if source_url == "internal:test"
                    else urllib.parse.urlsplit(source_url).hostname or "RSS источник"
                )
                with db() as connection:
                    connection.execute(
                        "INSERT OR IGNORE INTO sources(url,name,is_default) VALUES(?,?,0)",
                        (source_url, source_name),
                    )
                    source_row = connection.execute(
                        "SELECT * FROM sources WHERE url=?", (source_url,)
                    ).fetchone()
                    connection.execute(
                        "INSERT OR IGNORE INTO subscriptions(user_id,source_id) VALUES(?,?)",
                        (user_id, source_row["id"]),
                    )
                    source = dict(source_row)
                loaded = refresh_source(source)
                return self.send(200, {"ok": True, "id": source["id"], "loaded": loaded})

            if path == "/api/source/delete":
                source_id = self._id(data)
                with db() as connection:
                    connection.execute(
                        "DELETE FROM subscriptions WHERE user_id=? AND source_id=?",
                        (user_id, source_id),
                    )
                return self.send(200, {"ok": True})

            if path == "/api/posts":
                title = self._text(data, "title", 250)
                description = self._text(data, "description", 20000)
                with BUILTIN_LOCK:
                    with db() as connection:
                        connection.execute(
                            "INSERT INTO posts(title,description,published) VALUES(?,?,?)",
                            (title, description, now()),
                        )
                        source = connection.execute(
                            "SELECT * FROM sources WHERE url='internal:test'"
                        ).fetchone()
                        source = dict(source) if source else None
                    if source:
                        _refresh_source(source)
                return self.send(200, {"ok": True})

            if path == "/api/refresh":
                REFRESH_REQUESTED.set()
                return self.send(200, {"ok": True, "refreshing": True})

            return self.send(404, {"error": "Не найдено"})
        except SemanticModelError as exc:
            return self.send(503, {"error": str(exc)})
        except APIError as exc:
            return self.send(exc.status, {"error": exc.message})
        except ValueError as exc:
            return self.send(400, {"error": str(exc)})
        except Exception:
            return self.send(500, {"error": "Внутренняя ошибка сервера"})


class RadarHTTPServer(ThreadingHTTPServer):
    def server_bind(self):
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--prepare-model", action="store_true", help="Check GigaChat embeddings access, then exit")
    args = parser.parse_args()
    if args.prepare_model:
        try:
            encoder().embed_query("Проверка модели")
        except SemanticModelError as exc:
            parser.exit(1, f"{exc}\n")
        print(f"Модель готова: {MODEL_VERSION}")
        raise SystemExit(0)

    init()
    with RadarHTTPServer((args.host, args.port), Handler) as http_server:
        threading.Thread(target=worker, daemon=True).start()
        print(f"RSS Radar: http://{args.host}:{http_server.server_port}", flush=True)
        try:
            http_server.serve_forever()
        except KeyboardInterrupt:
            pass
