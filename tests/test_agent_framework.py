import unittest
import time
import tempfile
import os
import stat
from unittest.mock import patch

from backend import agent6_storage as storage
from backend.agent_framework.permissions import SQLitePermissionManager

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

    def test_revoking_capability_also_revokes_pending_approval(self):
        permissions = PermissionManager()
        permissions.grant("user", "file.write")
        permissions.approve("user", "file.write")
        permissions.revoke("user", "file.write")
        with self.assertRaises(PermissionDenied):
            permissions.require("user", "file.write", approval_required=True)

    def test_approval_cannot_be_created_without_a_grant(self):
        permissions = PermissionManager()
        with self.assertRaises(PermissionDenied):
            permissions.approve("user", "python.execute")


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db_path = storage.DB_PATH
        storage.close_connection()
        storage.DB_PATH = os.path.join(self.tmp.name, "registry-tests.db")
        storage.init_db()

    def tearDown(self):
        storage.close_connection()
        storage.DB_PATH = self.old_db_path
        self.tmp.cleanup()

    def test_register_execute_and_permission_check(self):
        permissions = PermissionManager()
        registry = ToolRegistry(permissions)
        registry.register(ToolSpec("sum", lambda values: sum(values), "math.calculate", argument_schema={"properties": {"values": {"type": "array"}}, "required": ["values"], "additionalProperties": False}))
        with self.assertRaises(PermissionDenied):
            registry.execute("sum", principal="user", arguments={"values": [1, 2]})
        permissions.grant("user", "math.calculate")
        self.assertEqual(registry.execute("sum", principal="user", arguments={"values": [1, 2]}), 3)

    def test_argument_schema_rejects_missing_extra_and_wrong_types(self):
        permissions = PermissionManager()
        permissions.grant("user", "math.calculate")
        registry = ToolRegistry(permissions)
        registry.register(ToolSpec(
            "add", lambda left, right: left + right, "math.calculate",
            argument_schema={"properties": {"left": {"type": "integer"}, "right": {"type": "integer"}},
                             "required": ["left", "right"], "additionalProperties": False},
        ))
        with self.assertRaisesRegex(ValueError, "Missing required"):
            registry.execute("add", principal="user", arguments={"left": 1})
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            registry.execute("add", principal="user", arguments={"left": 1, "right": 2, "admin": True})
        with self.assertRaisesRegex(ValueError, "must be integer"):
            registry.execute("add", principal="user", arguments={"left": True, "right": 2})
        with self.assertRaisesRegex(ValueError, "object"):
            registry.execute("add", principal="user", arguments=["not", "an object"])

    def test_tool_execution_is_audited_on_success_and_failure(self):
        tmp = tempfile.TemporaryDirectory()
        old_path = storage.DB_PATH
        storage.close_connection()
        storage.DB_PATH = os.path.join(tmp.name, "audit.db")
        storage.init_db()
        try:
            permissions = PermissionManager()
            permissions.grant("user", "math.calculate")
            registry = ToolRegistry(permissions)
            registry.register(ToolSpec("ok", lambda: 7, "math.calculate"))
            registry.register(ToolSpec("bad", lambda: (_ for _ in ()).throw(RuntimeError("failed")), "math.calculate"))
            self.assertEqual(registry.execute("ok", principal="user"), 7)
            with self.assertRaisesRegex(RuntimeError, "failed"):
                registry.execute("bad", principal="user")
            rows = storage.connection().execute(
                "SELECT tool_name,status,error FROM agent_tool_audit ORDER BY tool_name"
            ).fetchall()
            self.assertEqual([(r["tool_name"], r["status"]) for r in rows],
                             [("bad", "error"), ("ok", "success")])
            self.assertIn("failed", rows[0]["error"])
        finally:
            storage.close_connection()
            storage.DB_PATH = old_path
            tmp.cleanup()

    def test_duplicate_and_unknown_tools_rejected(self):
        registry = ToolRegistry(PermissionManager())
        spec = ToolSpec("noop", lambda: None, "noop")
        registry.register(spec)
        with self.assertRaises(ValueError):
            registry.register(spec)
        with self.assertRaises(KeyError):
            registry.execute("missing", principal="user")


class FactoryToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db_path = storage.DB_PATH
        storage.close_connection()
        storage.DB_PATH = os.path.join(self.tmp.name, "factory-tests.db")
        storage.init_db()

    def tearDown(self):
        storage.close_connection()
        storage.DB_PATH = self.old_db_path
        self.tmp.cleanup()

    def test_factory_registers_only_permission_checked_read_only_tools_by_default(self):
        from unittest.mock import Mock, patch
        from backend.agent_framework.factory import build_default_framework

        documents = Mock()
        documents.search_document.return_value = ["manual result"]
        with patch("backend.agent1_cloud_inference.call_llm", return_value=(None, "ok")), \\
             patch("backend.agent2_ltm.recall_memories", return_value=["saved fact"]), \\
             patch("document_processor.DocumentProcessor", return_value=documents):
            _, registry, permissions = build_default_framework()

        names = {item["name"] for item in registry.describe()}
        self.assertEqual(names, {"knowledge.search", "memory.recall"})
        self.assertNotIn("python.execute", names)
        self.assertEqual(
            registry.execute("knowledge.search", principal="user", arguments={"query": "hydraulics"}),
            ["manual result"],
        )
        self.assertEqual(
            registry.execute("memory.recall", principal="user", arguments={"query": "my preference"}),
            ["saved fact"],
        )
        with self.assertRaises(PermissionDenied):
            registry.execute("knowledge.search", principal="untrusted", arguments={"query": "secret"})
        rows = storage.connection().execute(
            "SELECT tool_name,status FROM agent_tool_audit ORDER BY tool_name"
        ).fetchall()
        self.assertEqual([(row["tool_name"], row["status"]) for row in rows],
                         [("knowledge.search", "success"), ("memory.recall", "success")])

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
    def test_execution_fails_closed_until_os_isolation_exists(self):
        with patch.dict(os.environ, {
            "AHKMED_NSJAIL_PATH": "",
            "AHKMED_PYTHON_ROOTFS": "",
            "AHKMED_NSJAIL_UID_MAPPING": "",
            "AHKMED_NSJAIL_GID_MAPPING": "",
        }), patch("backend.agent_framework.sandbox.shutil.which", return_value=None):
            result = PythonSandbox().run("print(sum(range(5)))")
        self.assertFalse(result.ok)
        self.assertIn("disabled", result.error.lower())
        self.assertIn("nsjail", result.error.lower())

    def test_unconfigured_worker_rejects_imports_and_file_access(self):
        # Python source is only rejected because execution is unconfigured.
        # Once configured, imports run inside the OS jail; isolation tests
        # verify that host files and host networking remain inaccessible.
        with patch.dict(os.environ, {
            "AHKMED_NSJAIL_PATH": "",
            "AHKMED_PYTHON_ROOTFS": "",
            "AHKMED_NSJAIL_UID_MAPPING": "",
            "AHKMED_NSJAIL_GID_MAPPING": "",
        }), patch("backend.agent_framework.sandbox.shutil.which", return_value=None):
            sandbox = PythonSandbox()
            for code in ("import os", "open('secret.txt')", "import math"):
                with self.subTest(code=code):
                    result = sandbox.run(code)
                    self.assertFalse(result.ok)
                    self.assertIn("disabled", result.error.lower())

    def test_worker_stays_disabled_without_nsjail_and_rootfs(self):
        with patch.dict(os.environ, {
            "AHKMED_NSJAIL_PATH": "",
            "AHKMED_PYTHON_ROOTFS": "",
            "AHKMED_NSJAIL_UID_MAPPING": "",
            "AHKMED_NSJAIL_GID_MAPPING": "",
        }), patch("backend.agent_framework.sandbox.shutil.which", return_value=None):
            result = PythonSandbox(nsjail_path=None, rootfs=None).run("print('hello')")
        self.assertFalse(result.ok)
        self.assertIn("nsjail", result.error.lower())

    def test_worker_command_has_isolation_and_no_host_mounts(self):
        sandbox = PythonSandbox(rootfs="/srv/ahkmed-python-rootfs", nsjail_path="/usr/bin/nsjail")
        command = sandbox._build_command("print('safe')")
        self.assertIn("--chroot", command)
        self.assertIn("--disable_proc", command)
        self.assertNotIn("--clone_newnet", command)
        self.assertEqual(command[command.index("--uid_mapping") + 1], "65534:100000:1")
        self.assertEqual(command[command.index("--gid_mapping") + 1], "65534:100000:1")
        self.assertIn("--iface_no_lo", command)
        self.assertNotIn("--user", command)
        self.assertNotIn("--group", command)
        self.assertIn("--tmpfsmount", command)
        self.assertIn("--rlimit_as", command)
        self.assertEqual(command[command.index("--rlimit_fsize") + 1], "1")
        self.assertNotIn("--bindmount", command)
        self.assertEqual(command[-4:], ["-I", "-S", "-c", "print('safe')"])

    def test_configuration_rejects_invalid_uid_gid_mapping(self):
        with patch.dict(os.environ, {
            "AHKMED_NSJAIL_UID_MAPPING": "65534:0:1",
            "AHKMED_NSJAIL_GID_MAPPING": "65534:100000:1",
        }):
            sandbox = PythonSandbox(rootfs="/srv/ahkmed-python-rootfs", nsjail_path="/bin/true")
            self.assertIn("UID/GID mappings", sandbox._configuration_error())

    def test_configuration_rejects_missing_rootfs_and_bad_binary(self):
        with tempfile.TemporaryDirectory() as rootfs:
            result = PythonSandbox(rootfs=rootfs, nsjail_path="/missing/nsjail").run("print(1)")
            self.assertFalse(result.ok)
            self.assertIn("nsjail", result.error.lower())

    def test_worker_has_no_host_environment_or_bind_mount_arguments(self):
        sandbox = PythonSandbox(rootfs="/srv/ahkmed-python-rootfs", nsjail_path="/usr/bin/nsjail")
        command = sandbox._build_command("print('probe')")
        self.assertNotIn("--bindmount", command)
        self.assertNotIn("--env", command)
        self.assertNotIn("--pass_fd", command)
        self.assertIn("--chroot", command)
        self.assertEqual(command[command.index("--chroot") + 1], "/srv/ahkmed-python-rootfs")

    def test_empty_and_oversized_inputs_are_rejected(self):
        sandbox = PythonSandbox()
        self.assertIn("non-empty", sandbox.run(" ").error)
        self.assertIn("20,000", sandbox.run("x" * 20001).error)


@unittest.skipUnless(
    os.environ.get("AHKMED_RUN_SANDBOX_INTEGRATION") == "1"
    and os.environ.get("AHKMED_PYTHON_ROOTFS")
    and os.environ.get("AHKMED_NSJAIL_PATH"),
    "requires manually provisioned nsjail rootfs; set AHKMED_RUN_SANDBOX_INTEGRATION=1",
)
class SandboxIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sandbox = PythonSandbox(
            rootfs=os.environ["AHKMED_PYTHON_ROOTFS"],
            nsjail_path=os.environ["AHKMED_NSJAIL_PATH"],
            timeout_seconds=2,
            output_limit=2048,
        )
        error = cls.sandbox._configuration_error()
        if error:
            raise unittest.SkipTest(error)

    def test_runs_simple_python_inside_worker(self):
        result = self.sandbox.run("print(6 * 7)")
        self.assertTrue(result.ok, result.error or result.stderr)
        self.assertEqual(result.stdout.strip(), "42")

    def test_host_file_is_not_visible_inside_chroot(self):
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as handle:
            handle.write("AHKMED_HOST_SECRET_SENTINEL")
            host_path = handle.name
        try:
            code = (
                "try:\n"
                " open(" + repr(host_path) + ").read()\n"
                " print('HOST_FILE_VISIBLE')\n"
                "except OSError:\n"
                " print('HOST_FILE_BLOCKED')\n"
            )
            result = self.sandbox.run(code)
            self.assertTrue(result.ok, result.error or result.stderr)
            self.assertEqual(result.stdout.strip(), "HOST_FILE_BLOCKED")
            self.assertNotIn("AHKMED_HOST_SECRET_SENTINEL", result.stdout)
        finally:
            os.unlink(host_path)

    def test_loopback_network_is_unavailable(self):
        import socket
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        try:
            code = (
                "import socket\n"
                "s=socket.socket(); s.settimeout(1)\n"
                "try:\n"
                " s.connect(('127.0.0.1', " + str(port) + ")); print('NETWORK_REACHED')\n"
                "except OSError:\n print('NETWORK_BLOCKED')\n"
            )
            result = self.sandbox.run(code)
            self.assertTrue(result.ok, result.error or result.stderr)
            self.assertEqual(result.stdout.strip(), "NETWORK_BLOCKED")
        finally:
            listener.close()

    def test_wall_clock_timeout_kills_infinite_loop(self):
        result = self.sandbox.run("while True: pass")
        self.assertFalse(result.ok)
        self.assertIn("timed out", result.error.lower())

    def test_output_limit_stops_noisy_worker(self):
        result = self.sandbox.run("print('X' * 100000)")
        self.assertFalse(result.ok)
        self.assertIn("output", result.error.lower())

    def test_tmp_is_writable_inside_worker(self):
        result = self.sandbox.run(
            "from pathlib import Path\n"
            "p=Path('/tmp/ahkmed-worker-test'); p.write_text('ok')\n"
            "print(p.read_text())"
        )
        self.assertTrue(result.ok, result.error or result.stderr)
        self.assertEqual(result.stdout.strip(), "ok")


class PersistentPermissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_path = storage.DB_PATH
        storage.close_connection()
        storage.DB_PATH = os.path.join(self.tmp.name, "permissions.db")
        storage.init_db()
        self.permissions = SQLitePermissionManager(approval_ttl_seconds=1)

    def tearDown(self):
        storage.close_connection()
        storage.DB_PATH = self.old_path
        self.tmp.cleanup()

    def test_grants_survive_manager_recreation(self):
        self.permissions.grant("worker", "documents.read")
        SQLitePermissionManager().check("worker", "documents.read")

    def test_approval_is_one_shot_and_expiring(self):
        self.permissions.grant("worker", "dangerous.action")
        self.permissions.approve("worker", "dangerous.action")
        self.permissions.require("worker", "dangerous.action", approval_required=True)
        with self.assertRaises(PermissionDenied):
            self.permissions.require("worker", "dangerous.action", approval_required=True)
        self.permissions.approve("worker", "dangerous.action")
        time.sleep(1.05)
        with self.assertRaises(PermissionDenied):
            self.permissions.require("worker", "dangerous.action", approval_required=True)

    def test_revoke_clears_grants_and_pending_approvals(self):
        self.permissions.grant("worker", "dangerous.action")
        self.permissions.approve("worker", "dangerous.action")
        self.permissions.revoke("worker", "dangerous.action")
        with self.assertRaises(PermissionDenied):
            self.permissions.require("worker", "dangerous.action", approval_required=True)

    def test_nested_approval_consumption_uses_savepoint(self):
        self.permissions.grant("worker", "dangerous.action")
        self.permissions.approve("worker", "dangerous.action")
        conn = storage.connection()
        with storage.transaction(conn, immediate=True):
            self.permissions.require("worker", "dangerous.action", approval_required=True)
            conn.execute("INSERT INTO settings(key,value) VALUES('nested_permission_test','1')")
        self.assertEqual(conn.execute(
            "SELECT value FROM settings WHERE key='nested_permission_test'"
        ).fetchone()[0], "1")


if __name__ == "__main__":
    unittest.main()
