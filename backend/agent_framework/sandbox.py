"""Best-effort isolated Python runner; not a substitute for an OS/container boundary."""
from dataclasses import dataclass
import ast
import json
import os
import subprocess
import sys
import tempfile


@dataclass
class SandboxResult:
    ok: bool
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    returncode: int | None = None


_ALLOWED_IMPORTS = {"math", "statistics", "json", "re"}
_BLOCKED_NAMES = {"open", "eval", "exec", "compile", "input", "__import__", "breakpoint"}
_BLOCKED_ATTRS = {"__class__", "__bases__", "__subclasses__", "__globals__", "__code__",
                  "__getattribute__", "__builtins__", "__mro__"}


class _Policy(ast.NodeVisitor):
    def visit_Import(self, node):
        for alias in node.names:
            if alias.name.split(".")[0] not in _ALLOWED_IMPORTS:
                raise ValueError(f"Import not allowed: {alias.name}")

    def visit_ImportFrom(self, node):
        if not node.module or node.module.split(".")[0] not in _ALLOWED_IMPORTS or node.level:
            raise ValueError(f"Import not allowed: {node.module}")

    def visit_Name(self, node):
        if node.id in _BLOCKED_NAMES or node.id.startswith("__"):
            raise ValueError(f"Name not allowed: {node.id}")

    def visit_Attribute(self, node):
        if node.attr.startswith("__") or node.attr in _BLOCKED_ATTRS:
            raise ValueError(f"Attribute not allowed: {node.attr}")
        self.generic_visit(node)


class PythonSandbox:
    def __init__(self, *, timeout_seconds=3, memory_mb=128, output_limit=16000):
        self.timeout_seconds = timeout_seconds
        self.memory_mb = memory_mb
        self.output_limit = output_limit

    def _validate(self, code):
        if not isinstance(code, str) or not code.strip() or len(code) > 20000:
            raise ValueError("Code must be non-empty and at most 20,000 characters")
        tree = ast.parse(code, mode="exec")
        _Policy().visit(tree)

    def run(self, code: str) -> SandboxResult:
        try:
            self._validate(code)
        except (SyntaxError, ValueError) as exc:
            return SandboxResult(False, error=str(exc))
        runner = (
            "import ast, builtins\n"
            "safe = {k:getattr(builtins,k) for k in "
            "('abs','all','any','bool','dict','enumerate','float','int','len','list','max','min','print','range','round','set','sorted','str','sum','tuple','zip') }\n"
            "safe['__build_class__'] = builtins.__build_class__\n"
            "allowed={'math','statistics','json','re'}\n"
            "def safe_import(name, globals=None, locals=None, fromlist=(), level=0):\n"
            "    if level or name.split('.')[0] not in allowed: raise ImportError('Import blocked by Ahkmed sandbox')\n"
            "    return builtins.__import__(name, globals, locals, fromlist, level)\n"
            "safe['__import__'] = safe_import\n"
            "import math, statistics, json, re\n"
            "g={'__builtins__':safe,'math':math,'statistics':statistics,'json':json,'re':re}\n"
            "exec(compile(" + repr(code) + ", '<ahkmed-sandbox>', 'exec'), g, g)\n"
        )
        with tempfile.TemporaryDirectory(prefix="ahkmed-py-") as cwd:
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONIOENCODING": "utf-8"}
            preexec = None
            if os.name == "posix":
                def limits():
                    import resource
                    resource.setrlimit(resource.RLIMIT_CPU, (self.timeout_seconds, self.timeout_seconds + 1))
                    cap = self.memory_mb * 1024 * 1024
                    resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
                    resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))
                    resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))
                preexec = limits
            try:
                proc = subprocess.run([sys.executable, "-I", "-S", "-c", runner],
                                      cwd=cwd, env=env, capture_output=True, text=True,
                                      timeout=self.timeout_seconds, check=False, preexec_fn=preexec)
                stdout, stderr = proc.stdout[:self.output_limit], proc.stderr[:self.output_limit]
                return SandboxResult(proc.returncode == 0, stdout, stderr,
                                     None if proc.returncode == 0 else "Python execution failed",
                                     proc.returncode)
            except subprocess.TimeoutExpired:
                return SandboxResult(False, error="Execution timed out")
            except Exception as exc:
                return SandboxResult(False, error=str(exc))
