import json
import socket
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import engine
import server
from engine import (
    MODEL_DIMENSION,
    MODEL_ID,
    QUERY_INSTRUCTION,
    GigaChatEncoder,
    match,
)


def fake_vector(text):
    """Deterministic 1024-d vector for offline semantic tests."""

    value = text.casefold()
    vector = np.zeros(MODEL_DIMENSION, dtype=np.float32)
    groups = (
        ("космос", "ракет", "спутник", "орбит"),
        ("пирог", "яблочн", "рецепт"),
        ("искусствен", "ии", "модел", "технолог", "модерац"),
    )
    for index, words in enumerate(groups):
        if any(word in value for word in words):
            vector[index] = 1.0
            break
    else:
        vector[3] = 1.0
    return vector


class FakeEncoder:
    def __init__(self):
        self.query_calls = []
        self.passage_calls = []

    def embed_query(self, text):
        self.query_calls.append(text)
        return fake_vector(text)

    def embed_passages(self, texts):
        texts = list(texts)
        self.passage_calls.extend(texts)
        if not texts:
            return np.empty((0, MODEL_DIMENSION), dtype=np.float32)
        return np.stack([fake_vector(text) for text in texts])

    def encode(self, texts, kind):
        texts = list(texts)
        if kind == "query":
            return np.stack([self.embed_query(text) for text in texts])
        return self.embed_passages(texts)



def rule(**overrides):
    value = {
        "name": "Тест",
        "kind": "keyword",
        "query": "нейросеть",
        "keywords": None,
        "field": "both",
        "mode": "any",
        "threshold": 0.78,
    }
    value.update(overrides)
    return value


class Engines(unittest.TestCase):
    def test_keyword_boundary_case_and_all(self):
        self.assertIsNotNone(match({"title": "НЕЙРОСЕТЬ работает", "description": ""}, rule()))
        self.assertIsNone(match({"title": "нейросетью", "description": ""}, rule()))
        self.assertIsNotNone(
            match(
                {"title": "Космос", "description": "Ракета"},
                rule(query="космос, ракета", mode="all"),
            )
        )
        self.assertIsNone(
            match(
                {"title": "Космос", "description": "Футбол"},
                rule(query="космос, ракета", mode="all"),
            )
        )

    def test_semantic_and_hybrid(self):
        semantic = rule(
            name="Космос",
            kind="semantic",
            query="космос",
            threshold=0.78,
        )
        with patch.object(engine, "encoder", return_value=FakeEncoder()):
            self.assertIsNotNone(
                match({"title": "Ракета вывела спутник на орбиту", "description": ""}, semantic)
            )
            self.assertIsNone(
                match({"title": "Рецепт яблочного пирога", "description": ""}, semantic)
            )
            hybrid = rule(
                name="ИИ и модели",
                kind="hybrid",
                query="разработка технологий искусственного интеллекта",
                keywords="ИИ",
                threshold=0.77,
            )
            self.assertIsNotNone(
                match(
                    {"title": "Локальная модель ИИ для модерации", "description": "Технология помогает редактору."},
                    hybrid,
                )
            )

    def test_gigachat_encoder_formats_query_and_normalizes(self):
        class Embeddings:
            def __init__(self):
                self.calls = []

            def create(self, model, input):
                self.calls.append((model, list(input)))
                data = [
                    SimpleNamespace(
                        index=index,
                        embedding=[3.0] + [0.0] * (MODEL_DIMENSION - 1),
                    )
                    for index in range(len(input))
                ]
                return SimpleNamespace(data=data)

        client = SimpleNamespace(embeddings=Embeddings())
        model = GigaChatEncoder(client=client)

        query = model.embed_query("космос")
        self.assertEqual(len(client.embeddings.calls), 1)
        used_model, inputs = client.embeddings.calls[0]
        self.assertEqual(used_model, MODEL_ID)
        self.assertEqual(
            inputs, [f"Instruct: {QUERY_INSTRUCTION}\nQuery: космос"]
        )
        self.assertAlmostEqual(float(np.linalg.norm(query)), 1.0, places=5)

        model.embed_passages(["", "Спутник на орбите"])
        used_model, inputs = client.embeddings.calls[1]
        self.assertEqual(used_model, MODEL_ID)
        self.assertEqual(inputs, ["Спутник на орбите"])

    def test_feed_parser(self):
        result = server.parse_feed(
            b'''<feed xmlns="http://www.w3.org/2005/Atom">
                <entry><id>x</id><title>Test</title><summary>Text</summary>
                <published>Tue, 02 Jan 2024 10:00:00 +0300</published>
                <link href="/news/a"/></entry>
            </feed>''',
            source_url="https://example.com/feeds/main.xml",
        )
        self.assertEqual(result[0]["link"], "https://example.com/news/a")
        self.assertEqual(result[0]["published"], "2024-01-02T07:00:00+00:00")
        with self.assertRaises(ValueError):
            server.parse_feed(b"<!DOCTYPE rss><rss/>")
        with self.assertRaises(ValueError):
            server.validate_url("http://127.0.0.1/feed")


class _MemoryServer:
    server_name = "127.0.0.1"
    server_port = 18765


class InProcessClient:
    def request(self, path, data=None, method=None):
        if not path.startswith("/"):
            path = "/api/" + path
        if method is None:
            method = "POST" if data is not None else "GET"
        body = json.dumps(data, ensure_ascii=False).encode() if data is not None else b""
        headers = [
            f"{method} {path} HTTP/1.1",
            "Host: 127.0.0.1:18765",
            "Connection: close",
            f"Content-Length: {len(body)}",
        ]
        if body:
            headers.append("Content-Type: application/json")
        request = ("\r\n".join(headers) + "\r\n\r\n").encode() + body
        client_sock, handler_sock = socket.socketpair()
        client_sock.settimeout(10)
        result = []

        def run_handler():
            with handler_sock:
                server.Handler(handler_sock, ("127.0.0.1", 50000), _MemoryServer())

        thread = threading.Thread(target=run_handler)
        thread.start()
        try:
            client_sock.sendall(request)
            client_sock.shutdown(socket.SHUT_WR)
            while part := client_sock.recv(65536):
                result.append(part)
        finally:
            client_sock.close()
        thread.join(timeout=10)
        if thread.is_alive():
            raise AssertionError("HTTP handler did not finish")
        raw = b"".join(result)
        head, body = raw.split(b"\r\n\r\n", 1)
        status = int(head.decode("latin1").split("\r\n", 1)[0].split()[1])
        content_type = next(
            line.split(":", 1)[1].strip()
            for line in head.decode("latin1").split("\r\n")
            if line.lower().startswith("content-type:")
        )
        payload = json.loads(body or b"{}") if content_type.startswith("application/json") else body
        return status, payload

    def api(self, path, data=None):
        return self.request(path, data)

    def state(self, user_id):
        status, payload = self.request(f"/api/state?user_id={user_id}")
        if status != 200:
            raise AssertionError((status, payload))
        return payload


class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = server.DB
        server.DB = Path(self.tmp.name) / "test.db"
        self.fake_encoder = FakeEncoder()
        self.server_encoder = patch.object(
            server, "encoder", return_value=self.fake_encoder
        )
        self.engine_encoder = patch.object(
            engine, "encoder", return_value=self.fake_encoder
        )
        self.server_encoder.start()
        self.engine_encoder.start()
        server.init()

    def tearDown(self):
        self.server_encoder.stop()
        self.engine_encoder.stop()
        server.DB = self.old_db
        self.tmp.cleanup()

    def client(self):
        return InProcessClient()

    def create_user(self, client, name):
        status, payload = client.api("users", {"name": name})
        self.assertEqual(status, 201)
        return payload["user"]["id"]

    def test_profiles_switch_without_auth_and_are_isolated(self):
        client = self.client()
        first = self.create_user(client, "Редактор науки")
        second = self.create_user(client, "Редактор спорта")
        self.assertNotEqual(first, second)
        self.assertGreaterEqual(len(client.state(first)["sources"]), 6)
        self.assertEqual(client.state(first)["filters"], [])
        status, created = client.api(
            "filters",
            {"user_id": first, **rule(query="нейросеть")},
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(client.state(first)["filters"]), 1)
        self.assertEqual(client.state(second)["filters"], [])
        self.assertIn("thresholds", client.state(first))

    def test_publish_through_rss_and_explain_reason(self):
        client = self.client()
        user_id = self.create_user(client, "Демонстратор")
        status, _ = client.api(
            "filters",
            {"user_id": user_id, **rule(query="нейросеть", name="ИИ")},
        )
        self.assertEqual(status, 200)
        status, _ = client.api(
            "posts",
            {
                "user_id": user_id,
                "title": "Нейросеть TEST",
                "description": "Демонстрационная статья из собственного RSS.",
            },
        )
        self.assertEqual(status, 200)
        state = client.state(user_id)
        article = next(item for item in state["articles"] if item["title"] == "Нейросеть TEST")
        self.assertEqual(article["reasons"][0]["kind"], "keyword")
        self.assertEqual(article["reasons"][0]["evidence"][0]["term"], "нейросеть")
        self.assertIn("Нейросеть TEST", client.request("/test-feed.xml")[1].decode())

    def test_external_source_is_persisted_after_reload(self):
        raw = """<rss version="2.0"><channel><item>
            <guid>external-1</guid><title>Спутник из RSS</title>
            <description>Публичная проверочная лента</description>
            <link>/article/1</link><pubDate>Tue, 02 Jan 2024 10:00:00 +0300</pubDate>
        </item></channel></rss>""".encode()

        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, size): return raw

        class FakeOpener:
            def open(self, request, timeout): return FakeResponse()

        old_validate = server.validate_url
        old_opener = server.urllib.request.build_opener
        server.validate_url = lambda url: None
        server.urllib.request.build_opener = lambda *args: FakeOpener()
        try:
            client = self.client()
            user_id = self.create_user(client, "RSS читатель")
            status, _ = client.api(
                "filters",
                {"user_id": user_id, **rule(query="спутник", name="Спутники")},
            )
            self.assertEqual(status, 200)
            status, _ = client.api("sources", {"user_id": user_id, "url": "https://feed.example.test/rss.xml"})
            self.assertEqual(status, 200)
            test_source_id = next(
                s["id"] for s in client.state(user_id)["sources"] if s["url"] == "internal:test"
            )
            self.assertEqual(client.api("source/delete", {"user_id": user_id, "id": test_source_id})[0], 200)
            server.init()
            self.assertNotIn(test_source_id, [s["id"] for s in client.state(user_id)["sources"]])
            source = next(s for s in client.state(user_id)["sources"] if s["url"] == "https://feed.example.test/rss.xml")
            self.assertEqual(source["article_count"], 1)
            article = next(a for a in client.state(user_id)["articles"] if a["title"] == "Спутник из RSS")
            self.assertEqual(article["link"], "https://feed.example.test/article/1")
        finally:
            server.validate_url = old_validate
            server.urllib.request.build_opener = old_opener

    def test_hybrid_vector_cache_is_written(self):
        client = self.client()
        user_id = self.create_user(client, "Гибрид")
        client.api(
            "filters",
            {
                "user_id": user_id,
                "name": "Космическая техника",
                "kind": "hybrid",
                "query": "исследование космоса",
                "keywords": "спутник",
                "field": "both",
                "mode": "any",
                "threshold": 0.77,
            },
        )
        client.api(
            "posts",
            {
                "user_id": user_id,
                "title": "Спутник вышел на орбиту",
                "description": "Исследование космоса продолжается.",
            },
        )
        old_text = server.article_text(
            {
                "title": "Спутник вышел на орбиту",
                "description": "Исследование космоса продолжается.",
            }
        )
        state = client.state(user_id)
        self.assertTrue(any(item["reasons"][0]["kind"] == "hybrid" for item in state["articles"]))
        with server.db() as connection:
            article = connection.execute(
                "SELECT vector,model_name,dimension FROM embeddings WHERE key=? AND model_name=?",
                (server.embedding_key("passage", old_text), server.MODEL_VERSION),
            ).fetchone()
            filter_vector = connection.execute(
                "SELECT vector,dimension FROM embeddings WHERE key=? AND model_name=?",
                (server.embedding_key("query", "исследование космоса"), server.MODEL_VERSION),
            ).fetchone()
        self.assertEqual(len(article["vector"]), MODEL_DIMENSION * 4)
        self.assertEqual(article["dimension"], MODEL_DIMENSION)
        self.assertEqual(article["model_name"], server.MODEL_VERSION)
        self.assertEqual(len(filter_vector["vector"]), MODEL_DIMENSION * 4)
        self.assertEqual(filter_vector["dimension"], MODEL_DIMENSION)

        server.init()
        with server.db() as connection:
            source = dict(connection.execute("SELECT * FROM sources WHERE url='internal:test'").fetchone())
        self.assertTrue(server.refresh_source(source))
        from unittest.mock import patch

        with patch.object(server, "encoder", side_effect=AssertionError("cache miss")):
            self.assertEqual(state["articles"], client.state(user_id)["articles"])

        new_text = server.article_text(
            {"title": "Спутник вышел на орбиту", "description": "Изменённый текст"}
        )
        with server.db() as connection:
            connection.execute("UPDATE posts SET description='Изменённый текст' WHERE title='Спутник вышел на орбиту'")
        self.assertTrue(server.refresh_source(source))
        client.state(user_id)
        with server.db() as connection:
            new_embedding = connection.execute(
                "SELECT vector FROM embeddings WHERE key=? AND model_name=?",
                (server.embedding_key("passage", new_text), server.MODEL_VERSION),
            ).fetchone()
            old_embedding = connection.execute(
                "SELECT vector FROM embeddings WHERE key=? AND model_name=?",
                (server.embedding_key("passage", old_text), server.MODEL_VERSION),
            ).fetchone()
        self.assertIsNotNone(new_embedding)
        self.assertIsNotNone(old_embedding)

    def test_embeddings_are_content_addressed_and_validated(self):
        client = self.client()
        user_id = self.create_user(client, "Кэш")
        client.api(
            "filters",
            {
                "user_id": user_id,
                "name": "Космос",
                "kind": "semantic",
                "query": "космос",
                "field": "both",
                "mode": "any",
                "threshold": 0.78,
            },
        )
        for _ in range(2):
            client.api(
                "posts",
                {
                    "user_id": user_id,
                    "title": "Одинаковый текст",
                    "description": "Одинаковое описание",
                },
            )
        client.state(user_id)
        text = server.article_text(
            {"title": "Одинаковый текст", "description": "Одинаковое описание"}
        )
        key = server.embedding_key("passage", text)
        query_key = server.embedding_key("query", "космос")
        with server.db() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM embeddings WHERE key=? AND model_name=?",
                (key, server.MODEL_VERSION),
            ).fetchone()[0]
            self.assertEqual(count, 1)
            self.assertIsNotNone(
                connection.execute(
                    "SELECT 1 FROM embeddings WHERE key=? AND model_name=? AND dimension=?",
                    (query_key, server.MODEL_VERSION, MODEL_DIMENSION),
                ).fetchone()
            )
            connection.execute(
                "UPDATE embeddings SET dimension=1 WHERE key=? AND model_name=?",
                (key, server.MODEL_VERSION),
            )
        client.state(user_id)
        with server.db() as connection:
            repaired = connection.execute(
                "SELECT dimension FROM embeddings WHERE key=? AND model_name=?",
                (key, server.MODEL_VERSION),
            ).fetchone()
            connection.execute(
                "UPDATE embeddings SET model_name='legacy-model' WHERE key=? AND model_name=?",
                (key, server.MODEL_VERSION),
            )
        self.assertEqual(repaired["dimension"], MODEL_DIMENSION)

        client.state(user_id)
        with server.db() as connection:
            current = connection.execute(
                "SELECT vector FROM embeddings WHERE key=? AND model_name=?",
                (key, server.MODEL_VERSION),
            ).fetchone()
            legacy = connection.execute(
                "SELECT vector FROM embeddings WHERE key=? AND model_name='legacy-model'",
                (key,),
            ).fetchone()
        self.assertIsNotNone(current)
        self.assertIsNotNone(legacy)

    def test_init_migrates_legacy_embedding_storage(self):
        legacy = Path(self.tmp.name) / "legacy.db"
        vector = b"\x01\x00\x00\x00" * MODEL_DIMENSION
        with sqlite3.connect(legacy) as connection:
            connection.executescript(
                """
                CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
                CREATE TABLE sources(
                    id INTEGER PRIMARY KEY, url TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL, error TEXT, checked TEXT,
                    is_default INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE subscriptions(
                    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                    source_id INTEGER REFERENCES sources(id) ON DELETE CASCADE,
                    PRIMARY KEY(user_id, source_id));
                CREATE TABLE filters(
                    id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT NOT NULL,
                    kind TEXT NOT NULL, query TEXT NOT NULL, keywords TEXT,
                    field TEXT NOT NULL, mode TEXT NOT NULL, threshold REAL NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE articles(
                    id INTEGER PRIMARY KEY, source_id INTEGER, guid TEXT, title TEXT,
                    description TEXT, link TEXT, published TEXT,
                    embedding_title BLOB, embedding_description BLOB,
                    embedding_both BLOB, embedding_model TEXT,
                    UNIQUE(source_id, guid));
                CREATE TABLE posts(
                    id INTEGER PRIMARY KEY, title TEXT NOT NULL,
                    description TEXT NOT NULL, published TEXT NOT NULL);
                CREATE TABLE filter_embeddings(
                    filter_id INTEGER PRIMARY KEY REFERENCES filters(id) ON DELETE CASCADE,
                    vector BLOB NOT NULL, model TEXT NOT NULL,
                    dimension INTEGER NOT NULL);
                """
            )
            connection.execute(
                "INSERT INTO sources(id,url,name) VALUES(1,'internal:test','Тестовый канал')"
            )
            connection.execute(
                """INSERT INTO filters(id,user_id,name,kind,query,field,mode,threshold)
                   VALUES(1,1,'Космос','semantic','исследование космоса','both','any',0.78)"""
            )
            connection.execute(
                """INSERT INTO articles(id,source_id,guid,title,description,
                       embedding_title,embedding_description,embedding_both,embedding_model)
                   VALUES(1,1,'g1','Спутник','Орбита',?,?,?,?)""",
                (vector, vector, vector, server.LEGACY_E5_MODEL_VERSION),
            )
            connection.execute(
                """INSERT INTO filter_embeddings(filter_id,vector,model,dimension)
                   VALUES(1,?,?,?)""",
                (vector, server.LEGACY_E5_MODEL_VERSION, MODEL_DIMENSION),
            )

        server.DB = legacy
        server.init()

        expected = {
            server.embedding_key("passage", "Спутник"),
            server.embedding_key("passage", "Орбита"),
            server.embedding_key("passage", "Спутник. Орбита"),
            server.embedding_key("query", "исследование космоса"),
        }
        with server.db() as connection:
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(articles)")
            }
            self.assertFalse(columns & set(server.LEGACY_EMBEDDING_COLUMNS))
            self.assertIsNone(
                connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='filter_embeddings'"
                ).fetchone()
            )
            rows = connection.execute(
                "SELECT key,vector,dimension,model_name FROM embeddings"
            ).fetchall()
        self.assertEqual({row["key"] for row in rows}, expected)
        for row in rows:
            self.assertEqual(len(row["vector"]), MODEL_DIMENSION * 4)
            self.assertEqual(row["dimension"], MODEL_DIMENSION)
            self.assertEqual(row["model_name"], server.LEGACY_E5_MODEL_VERSION)
            self.assertNotEqual(row["model_name"], server.MODEL_VERSION)


if __name__ == "__main__":
    unittest.main(verbosity=2)
