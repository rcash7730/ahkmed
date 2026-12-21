"""Typed tool registry with permission checks and bounded execution."""
from dataclasses import dataclass
from typing import Any, Callable
import time


@dataclass(frozen=True)
class ToolSpec:
    name: str
    handler: Callable
    capability: str
    description: str = ""
    approval_required: bool = False
    timeout_seconds: float = 15.0


class ToolRegistry:
    def __init__(self, permissions):
        self.permissions = permissions
        self._tools = {}

    def register(self, spec: ToolSpec) -> None:
        if not isinstance(spec, ToolSpec) or not spec.name or not callable(spec.handler):
            raise ValueError("A valid ToolSpec is required")
        if spec.name in self._tools:
            raise ValueError(f"Tool already registered: {spec.name}")
        if spec.timeout_seconds <= 0:
            raise ValueError("Tool timeout must be positive")
        self._tools[spec.name] = spec

    def describe(self):
        return [{"name": s.name, "description": s.description, "capability": s.capability,
                 "approval_required": s.approval_required} for s in self._tools.values()]

    def execute(self, name: str, *, principal: str, arguments: dict | None = None):
        spec = self._tools.get(name)
        if spec is None:
            raise KeyError(f"Unknown tool: {name}")
        self.permissions.require(principal, spec.capability,
                                 approval_required=spec.approval_required)
        started = time.monotonic()
        # Handlers should enforce their own I/O deadlines. Python cannot safely
        # interrupt an arbitrary in-process callable after a timeout.
        result = spec.handler(**(arguments or {}))
        if time.monotonic() - started > spec.timeout_seconds:
            raise TimeoutError(f"Tool {name!r} exceeded its {spec.timeout_seconds}s budget")
        return result
