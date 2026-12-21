"""Focused integration test for the opt-in agent API."""
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from backend import agent6_storage as storage
import app as app_module


class AgentRouteIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db_path = storage.DB_PATH
        storage.close_connection()
        storage.DB_PATH = os.path.join(self.tmp.name, "agent-test.db")
        storage.init_db()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app_module.Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        storage.close_connection()
        storage.DB_PATH = self.old_db_path
        self.tmp.cleanup()

    def post(self, payload):
        req = Request(self.base + "/api/agents/run", data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(req, timeout=5) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_route_is_disabled_by_default_and_opt_in(self):
        status, data = self.post({"text": "hello"})
        self.assertEqual(status, 403)
        storage.save_settings({"agent_framework_enabled": True})
        with patch("backend.agent_framework.factory.call_llm", return_value=("", "agent reply")):
            status, data = self.post({"text": "hello"})
        self.assertEqual(status, 200)
        self.assertEqual(data["agent"], "general")
        self.assertEqual(data["output"], "agent reply")
        status, data = self.post({"text": ""})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
