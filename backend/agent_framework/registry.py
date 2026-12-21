"""Validated tool registry with permission checks and audit records."""
from dataclasses import dataclass, field
from typing import Callable
import json
import time
import uuid


_TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    handler: Callable
    capability: str
    description: str = ""
    approval_required: bool = False
    timeout_seconds: float = 15.0
    argument_schema: dict = field(default_factory=dict)


class ToolRegistry:
    def __init__(self, permissions, connection_factory=None):
        self.permissions = permissions
        self._tools = {}
        if connection_factory is None:
            try:
                from backend.agent6_storage import connection
                connection_factory = connection
            except ImportError:
                connection_factory = None
        self._connection = connection_factory

    def register(self, spec: ToolSpec) -> None:
        if not isinstance(spec, ToolSpec) or not isinstance(spec.name, str) or not spec.name.strip() or not callable(spec.handler):
            raise ValueError("A valid ToolSpec is required")
        if not isinstance(spec.capability, str) or not spec.capability.strip():
            raise ValueError("Tool capability must be non-empty")
        if spec.name in self._tools:
            raise ValueError(f"Tool already registered: {spec.name}")
        if spec.timeout_seconds <= 0:
            raise ValueError("Tool timeout must be positive")
        schema = spec.argument_schema or {}
        if not isinstance(schema, dict) or set(schema) - {"properties", "required", "additionalProperties"}:
            raise ValueError("Invalid tool argument schema")
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(properties, dict) or not isinstance(required, list) or any(k not in properties for k in required):
            raise ValueError("Invalid tool argument schema properties/required")
        for name, definition in properties.items():
            if not isinstance(name, str) or not isinstance(definition, dict) or definition.get("type") not in _TYPE_CHECKS:
                raise ValueError(f"Invalid argument definition: {name!r}")
        self._tools[spec.name] = spec

    def describe(self):
        return [{"name": s.name, "description": s.description, "capability": s.capability,
                 "approval_required": s.approval_required, "argument_schema": s.argument_schema}
                for s in self._tools.values()]

    @staticmethod
    def _validate_arguments(spec, arguments):
        if not isinstance(arguments, dict):
            raise ValueError("Tool arguments must be an object")
        schema = spec.argument_schema or {}
        props = schema.get("properties", {})
        required = schema.get("required", [])
        missing = set(required) - set(arguments)
        if missing:
            raise ValueError("Missing required tool arguments: " + ", ".join(sorted(missing)))
        if schema.get("additionalProperties", False) is False:
            extra = set(arguments) - set(props)
            if extra:
                raise ValueError("Unexpected tool arguments: " + ", ".join(sorted(extra)))
        for key, value in arguments.items():
            if key not in props:
                continue
            definition = props[key]
            if not _TYPE_CHECKS[definition["type"]](value):
                raise ValueError(f"Tool argument {key!r} must be {definition['type']}")
            if isinstance(value, str) and len(value) > definition.get("maxLength", 20000):
                raise ValueError(f"Tool argument {key!r} is too long")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if "minimum" in definition and value < definition["minimum"]:
                    raise ValueError(f"Tool argument {key!r} is below minimum")
                if "maximum" in definition and value > definition["maximum"]:
                    raise ValueError(f"Tool argument {key!r} exceeds maximum")

    def _audit(self, audit_id, principal, spec, status, started, finished=None, error=None):
        if self._connection is None:
            return
        conn = self._connection()
        from backend.agent6_storage import transaction
        with transaction(conn, immediate=True):
            conn.execute(
                """INSERT INTO agent_tool_audit(id,principal,tool_name,capability,status,started_at,finished_at,error)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (audit_id, principal, spec.name, spec.capability, status, started, finished,
                 (str(error)[:1000] if error else None)),
            )

    def execute(self, name: str, *, principal: str, arguments: dict | None = None):
        spec = self._tools.get(name)
        if spec is None:
            raise KeyError(f"Unknown tool: {name}")
        args = {} if arguments is None else arguments
        self._validate_arguments(spec, args)
        self.permissions.require(principal, spec.capability, approval_required=spec.approval_required)
        started = time.time()
        monotonic_started = time.monotonic()
        audit_id = uuid.uuid4().hex
        try:
            result = spec.handler(**args)
            if time.monotonic() - monotonic_started > spec.timeout_seconds:
                raise TimeoutError(f"Tool {name!r} exceeded its {spec.timeout_seconds}s budget")
        except Exception as exc:
            self._audit(audit_id, principal, spec, "error", started, time.time(), exc)
            raise
        self._audit(audit_id, principal, spec, "success", started, time.time())
        return result
