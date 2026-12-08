import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
from engine import MODEL_DIMENSION, match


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

    def test_semantic_onnx_and_hybrid(self):
        semantic = rule(
            name="Космос",
            kind="semantic",
            query="космос",
            threshold=0.78,
        )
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
        server.init()

    def tearDown(self):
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
        state = client.state(user_id)
        self.assertTrue(any(item["reasons"][0]["kind"] == "hybrid" for item in state["articles"]))
        with server.db() as connection:
            article = connection.execute("SELECT embedding_both FROM articles WHERE title LIKE 'Спутник вышел%'").fetchone()
            filter_vector = connection.execute("SELECT vector FROM filter_embeddings").fetchone()
        self.assertEqual(len(article["embedding_both"]), MODEL_DIMENSION * 4)
        self.assertEqual(len(filter_vector["vector"]), MODEL_DIMENSION * 4)

        server.init()
        with server.db() as connection:
            source = dict(connection.execute("SELECT * FROM sources WHERE url='internal:test'").fetchone())
        self.assertTrue(server.refresh_source(source))
        from unittest.mock import patch

        with patch.object(server, "encoder", side_effect=AssertionError("cache miss")):
            self.assertEqual(state["articles"], client.state(user_id)["articles"])

        with server.db() as connection:
            connection.execute("UPDATE posts SET description='Изменённый текст' WHERE title='Спутник вышел на орбиту'")
        self.assertTrue(server.refresh_source(source))
        with server.db() as connection:
            updated = connection.execute("SELECT embedding_both FROM articles WHERE title='Спутник вышел на орбиту'").fetchone()
        self.assertIsNone(updated["embedding_both"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
