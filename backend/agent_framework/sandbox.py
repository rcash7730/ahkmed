"""Fail-closed Python execution placeholder pending an OS isolation backend.

AST filtering and restricted builtins are not a security boundary. In particular,
Python object introspection and formatting features can bypass simplistic filters.
This class intentionally refuses execution until a separately maintained OS-level
sandbox runner is integrated and verified.
"""
from dataclasses import dataclass


@dataclass
class SandboxResult:
    ok: bool
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    returncode: int | None = None


class PythonSandbox:
    def __init__(self, *, timeout_seconds=3, memory_mb=128, output_limit=16000):
        self.timeout_seconds = timeout_seconds
        self.memory_mb = memory_mb
        self.output_limit = output_limit

    def run(self, code: str) -> SandboxResult:
        if not isinstance(code, str) or not code.strip():
            return SandboxResult(False, error="Code must be a non-empty string")
        if len(code) > 20000:
            return SandboxResult(False, error="Code exceeds 20,000 characters")
        return SandboxResult(
            False,
            error=("Python execution is disabled: no verified OS-level sandbox runner "
                   "is configured. Do not execute untrusted Python in the application process.")
        )
