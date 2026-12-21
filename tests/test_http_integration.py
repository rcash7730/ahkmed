"""HTTP/API, cloud-restore, and background-worker integration tests.

Every test uses a disposable SQLite database and mocks external AI/network services.
"""
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from backend import agent6_storage as storage
from backend import agent2_ltm
import app as app_module


class HTTPIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db_path = storage.DB_PATH
        storage.close_connection()
        storage.DB_PATH = os.path.join(self.tmp.name, "http-test.db")
        storage.init_db()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app_module.Handler)
        self.server.daemon_threads = True
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.chat_id = None

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=5)
        storage.close_connection()
        storage.DB_PATH = self.old_db_path
        self.tmp.cleanup()

    def request(self, method, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = Request(self.base + path, data=data, method=method,
                      headers={"Content-Type": "application/json"} if data is not None else {})
        try:
            with urlopen(req, timeout=5) as response:
                body = response.read()
                content_type = response.headers.get("Content-Type", "")
                return response.status, body, content_type
        except HTTPError as exc:
            return exc.code, exc.read(), exc.headers.get("Content-Type", "")

    def json_request(self, method, path, payload=None):
        status, body, content_type = self.request(method, path, payload)
        return status, json.loads(body.decode("utf-8")) if body else {}, content_type

    def create_chat(self):
        status, data, _ = self.json_request("POST", "/api/chats", {"title": "HTTP test"})
        self.assertEqual(status, 200, data)
        self.chat_id = data["id"]
        return self.chat_id

    def test_get_routes_and_static_fallback(self):
        status, data, _ = self.json_request("GET", "/api/bootstrap")
        self.assertEqual(status, 200)
        self.assertTrue(data["characters"])
        self.assertNotIn("cloud_api_key", data["settings"])

        chat_id = self.create_chat()
        status, data, _ = self.json_request("GET", f"/api/chats/{chat_id}/messages")
        self.assertEqual(status, 200)
        self.assertIn("messages", data)

        status, data, _ = self.json_request("GET", "/api/memory?q=hello&character_id=char_ahkmed")
        self.assertEqual(status, 200)
        self.assertIn("memories", data)
        self.assertIn("recall", data)

        status, data, _ = self.json_request("GET", "/api/cloud/sync/export")
        self.assertEqual(status, 200)
        self.assertIn("settings", data)
        self.assertIn("messages", data)

        status, body, content_type = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", content_type)
        self.assertTrue(body)

        status, body, _ = self.request("GET", "/not-a-real-static-file")
        self.assertEqual(status, 200)  # Existing app behavior: unknown assets fall back to index.
        self.assertTrue(body)

        status, body, content_type = self.request("GET", "/api/no-such-route")
        self.assertEqual(status, 200)  # Existing GET fallback serves index.html for non-API paths.
        self.assertIn("text/html", content_type)
        self.assertTrue(body)

    def test_post_crud_and_utility_routes(self):
        status, data, _ = self.json_request("POST", "/api/settings", {"temperature": 0.42})
        self.assertEqual(status, 200)
        self.assertAlmostEqual(storage.get_settings()["temperature"], 0.42)

        status, data, _ = self.json_request("POST", "/api/personas", {"name": "Test Persona", "bio": "test"})
        self.assertEqual(status, 200)
        persona_id = data["id"]

        status, data, _ = self.json_request("POST", "/api/characters", {"name": "HTTP Character"})
        self.assertEqual(status, 200)
        character_id = data["id"]

        status, data, _ = self.json_request("POST", "/api/characters/import-tavern", {"base64": __import__("base64").b64encode(b'{"name":"Card Import"}').decode()})
        self.assertEqual(status, 200)
        imported_character_id = data["id"]

        status, data, _ = self.json_request("POST", "/api/lorebooks", {"title": "HTTP Lore", "keywords": "http,test", "content": "Lore body"})
        self.assertEqual(status, 200)
        lore_id = data["id"]

        chat_id = self.create_chat()
        status, data, _ = self.json_request("POST", "/api/chats/switch-branch", {"chat_id": chat_id, "node_id": "missing-node"})
        self.assertEqual(status, 200)
        self.assertIn("messages", data)

        with storage.transaction(immediate=True) as conn:
            conn.execute(
                "INSERT INTO messages(id,chat_id,parent_id,role,content,created_at) VALUES(?,?,?,?,?,?)",
                ("edit-me", chat_id, None, "user", "old content", time.time()),
            )
        status, data, _ = self.json_request("POST", "/api/chats/edit-message", {"message_id": "edit-me", "content": "new content"})
        self.assertEqual(status, 200)
        self.assertEqual(data["messages"][-1]["content"], "new content")

        status, data, _ = self.json_request("POST", "/api/memory/add", {"text": "I prefer integration tests", "character_id": character_id, "chat_id": chat_id})
        self.assertEqual(status, 200)
        memory_id = data["id"]

        with patch.object(app_module, "ingest_conversation", return_value={"facts_added": 1, "edges_added": 0, "impression": ""}):
            status, data, _ = self.json_request("POST", "/api/memory/ingest", {"chat_id": chat_id, "character_id": character_id})
        self.assertEqual(status, 200)
        self.assertEqual(data["facts_added"], 1)

        status, data, _ = self.json_request("POST", "/api/memory/impression", {"character_id": character_id, "summary": "Test impression"})
        self.assertEqual(status, 200)

        with patch.object(app_module, "synthesize_cloud_tts", return_value=b"fake-audio"):
            status, body, content_type = self.request("POST", "/api/tts", {"text": "hello"})
        self.assertEqual(status, 200)
        self.assertEqual(content_type, "audio/mpeg")
        self.assertEqual(body, b"fake-audio")

        with patch.object(app_module, "generate_cloud_image", return_value={"image": "data:image/png;base64,AA=="}):
            status, data, _ = self.json_request("POST", "/api/cloud/image", {"prompt": "test"})
        self.assertEqual(status, 200)
        self.assertTrue(data["image"])

        # A valid, intentionally empty snapshot exercises the route-level restore path.
        status, data, _ = self.json_request("POST", "/api/cloud/sync/import", {"settings": {"temperature": 0.5}, "characters": []})
        self.assertEqual(status, 200)
        self.assertTrue(data["imported"]["imported"])

        for path in (f"/api/memory/{memory_id}", f"/api/characters/{character_id}",
                     f"/api/characters/{imported_character_id}", f"/api/lorebooks/{lore_id}",
                     f"/api/personas/{persona_id}"):
            status, data, _ = self.json_request("DELETE", path)
            self.assertEqual(status, 200, (path, data))

    def test_chat_stream_success_and_llm_failure(self):
        chat_id = self.create_chat()
        storage.save_settings({"auto_ltm": False})

        def good_stream(*args, **kwargs):
            return iter([("", "Hello "), ("", "from test")])

        with patch.object(app_module, "call_llm", side_effect=good_stream):
            status, body, content_type = self.request("POST", "/api/chat/stream", {"chat_id": chat_id, "user_text": "Hi"})
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", content_type)
        self.assertIn(b'"type": "done"', body)

        def bad_stream(*args, **kwargs):
            raise RuntimeError("mock model failure")

        with patch.object(app_module, "call_llm", side_effect=bad_stream):
            status, body, content_type = self.request("POST", "/api/chat/stream", {"chat_id": chat_id, "user_text": "Trigger failure"})
        self.assertEqual(status, 200)
        self.assertIn(b'"type": "error"', body)

    def test_cloud_restore_is_atomic_on_constraint_failure(self):
        storage.save_settings({"restore_marker": "keep"})
        with storage.transaction(immediate=True) as conn:
            conn.execute("INSERT INTO characters(id,name) VALUES('keep-character','Keep me')")

        # This row passes the column whitelist but violates NOT NULL on characters.name.
        bundle = {"settings": {"restore_marker": "replace"}, "characters": [{"id": "bad-row"}]}
        status, data, _ = self.json_request("POST", "/api/cloud/sync/import", bundle)
        self.assertEqual(status, 400)
        self.assertIn("error", data)
        self.assertEqual(storage.get_settings()["restore_marker"], "keep")
        self.assertIsNotNone(storage.connection().execute(
            "SELECT 1 FROM characters WHERE id='keep-character'"
        ).fetchone())

    def test_ingestion_model_failure_and_malformed_json_fall_back_safely(self):
        storage.save_settings({"provider": "cloud", "cloud_api_key": "test-key"})
        transcript = "User: I prefer isolated temporary databases."
        with patch.object(agent2_ltm, "call_llm", side_effect=RuntimeError("offline")):
            result = agent2_ltm.ingest_conversation("chat-x", "char_ahkmed", transcript)
        self.assertGreaterEqual(result["facts_added"], 1)

        with patch.object(agent2_ltm, "call_llm", return_value=(None, "not valid JSON")):
            result = agent2_ltm.ingest_conversation("chat-y", "char_ahkmed", transcript)
        self.assertGreaterEqual(result["facts_added"], 1)

    def test_ingestion_database_write_failure_propagates_and_worker_cleans_up(self):
        storage.save_settings({"provider": "cloud", "cloud_api_key": "test-key"})
        with patch.object(agent2_ltm, "call_llm", side_effect=RuntimeError("offline")):
            with patch.object(agent2_ltm, "add_memory", side_effect=RuntimeError("disk write failed")):
                with self.assertRaisesRegex(RuntimeError, "disk write failed"):
                    app_module.ingest_background(
                        "chat-x", "char_ahkmed", "User: I prefer a reliable test."
                    )
        self.assertIsNone(getattr(storage._local, "connection", None))

    def test_background_ingestion_failure_releases_connection(self):
        # The background wrapper must close its thread-local connection even when
        # the model/inference layer throws unexpectedly.
        with patch.object(app_module, "ingest_conversation", side_effect=RuntimeError("simulated ingestion failure")):
            with self.assertRaisesRegex(RuntimeError, "simulated ingestion failure"):
                app_module.ingest_background("chat-x", "char-x", "test transcript")
        self.assertIsNone(getattr(storage._local, "connection", None))

    def test_unknown_delete_and_post_routes_return_json_404(self):
        for method, path in (("POST", "/api/no-such-route"), ("DELETE", "/api/no-such-route")):
            status, data, content_type = self.json_request(method, path, {})
            self.assertEqual(status, 404, (method, path, data))
            self.assertIn("application/json", content_type)


if __name__ == "__main__":
    unittest.main()
