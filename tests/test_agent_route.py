"""Agent route integration coverage using the existing HTTP test fixture."""
from tests.test_http_integration import HttpIntegrationTests


class AgentRouteIntegrationTests(HttpIntegrationTests):
    def test_agent_route_is_disabled_by_default_and_opt_in(self):
        chat_id = self.create_chat()
        status, data, _ = self.json_request("POST", "/api/agents/run", {"text": "hello"})
        self.assertEqual(status, 403)
        storage = __import__("backend.agent6_storage", fromlist=["save_settings"])
        storage.save_settings({"agent_framework_enabled": True})
        with patch("backend.agent_framework.factory.call_llm", return_value=("", "agent reply")):
            status, data, _ = self.json_request("POST", "/api/agents/run", {"text": "hello"})
        self.assertEqual(status, 200)
        self.assertEqual(data["agent"], "general")
        self.assertEqual(data["output"], "agent reply")
        status, data, _ = self.json_request("POST", "/api/agents/run", {"text": ""})
        self.assertEqual(status, 400)
