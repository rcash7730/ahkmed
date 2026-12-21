import unittest

from backend.agent_framework import (
    AgentOrchestrator, AgentRequest, PermissionManager, PermissionDenied,
    PythonSandbox, ToolRegistry, ToolSpec,
)
from backend.agent_framework.agents import GeneralAgent, KnowledgeAgent, MemoryAgent


class PermissionTests(unittest.TestCase):
    def test_capability_required_and_revocable(self):
        permissions = PermissionManager()
        with self.assertRaises(PermissionDenied):
            permissions.check("user", "memory.read")
        permissions.grant("user", "memory.read")
        permissions.check("user", "memory.read")
        permissions.revoke("user", "memory.read")
        with self.assertRaises(PermissionDenied):
            permissions.check("user", "memory.read")

    def test_sensitive_capability_requires_one_shot_approval(self):
        permissions = PermissionManager()
        permissions.grant("user", "python.execute")
        with self.assertRaises(PermissionDenied):
            permissions.require("user", "python.execute", approval_required=True)
        permissions.approve("user", "python.execute")
        permissions.require("user", "python.execute", approval_required=True)
        with self.assertRaises(PermissionDenied):
            permissions.require("user", "python.execute", approval_required=True)


class RegistryTests(unittest.TestCase):
    def test_register_execute_and_permission_check(self):
        permissions = PermissionManager()
        registry = ToolRegistry(permissions)
        registry.register(ToolSpec("sum", lambda values: sum(values), "math.calculate"))
        with self.assertRaises(PermissionDenied):
            registry.execute("sum", principal="user", arguments={"values": [1, 2]})
        permissions.grant("user", "math.calculate")
        self.assertEqual(registry.execute("sum", principal="user", arguments={"values": [1, 2]}), 3)

    def test_duplicate_and_unknown_tools_rejected(self):
        registry = ToolRegistry(PermissionManager())
        spec = ToolSpec("noop", lambda: None, "noop")
        registry.register(spec)
        with self.assertRaises(ValueError):
            registry.register(spec)
        with self.assertRaises(KeyError):
            registry.execute("missing", principal="user")


class OrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.agents = {
            "general": GeneralAgent(lambda text: self.calls.append(("general", text)) or "ok"),
            "knowledge": KnowledgeAgent(lambda text: self.calls.append(("knowledge", text)) or ["doc"]),
            "memory": MemoryAgent(lambda text: self.calls.append(("memory", text)) or ["fact"]),
        }
        self.orchestrator = AgentOrchestrator(self.agents)

    def test_routes_knowledge_and_memory_intents(self):
        result = self.orchestrator.handle(AgentRequest("search my documents for hydraulics"))
        self.assertEqual(result.agent, "knowledge")
        self.assertEqual(result.output, ["doc"])
        result = self.orchestrator.handle(AgentRequest("what do you know about me"))
        self.assertEqual(result.agent, "memory")
        self.assertEqual(result.output, ["fact"])

    def test_explicit_route_and_fallback(self):
        result = self.orchestrator.handle(AgentRequest("hello", preferred_agent="missing"))
        self.assertEqual(result.agent, "general")
        self.assertIn("unavailable", result.route_reason)
        with self.assertRaises(ValueError):
            self.orchestrator.handle(AgentRequest(" "))


class SandboxTests(unittest.TestCase):
    def test_basic_python_executes_in_subprocess(self):
        result = PythonSandbox().run("print(sum(range(5)))")
        self.assertTrue(result.ok, result.stderr or result.error)
        self.assertEqual(result.stdout.strip(), "10")

    def test_disallowed_import_and_file_access_are_rejected(self):
        sandbox = PythonSandbox()
        self.assertFalse(sandbox.run("import os").ok)
        self.assertFalse(sandbox.run("open('secret.txt')").ok)

    def test_allowlisted_import_works(self):
        result = PythonSandbox().run("import math\\nprint(math.sqrt(81))")
        self.assertTrue(result.ok, result.stderr or result.error)
        self.assertEqual(result.stdout.strip(), "9.0")

    def test_timeout_and_output_are_bounded(self):
        result = PythonSandbox(timeout_seconds=1).run("while True:\n    pass")
        self.assertFalse(result.ok)
        self.assertTrue(result.error)


if __name__ == "__main__":
    unittest.main()
