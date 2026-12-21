# Phase C — Agent framework foundation

This change adds a framework layer without changing the existing chat route or database schema.

## Components

- `AgentOrchestrator`: deterministic intent routing, preferred-agent selection, and fallback.
- Specialized agent adapters: general, knowledge, memory, coding, and research.
- `ToolRegistry`: unique tool registration and capability-checked execution.
- `PermissionManager`: per-principal grants, revocation, and one-shot explicit approvals.
- `PythonSandbox`: fail-closed execution gate. Python execution is intentionally disabled until a verified OS-level isolation backend is integrated.

## Security boundary

Python execution is deliberately disabled. AST filters, restricted builtins, temporary directories, and subprocess resource limits are not sufficient isolation: Python object introspection and formatting features can bypass simplistic filters, and a child process running as the application account may still read that account's files. Do not enable arbitrary code execution until a dedicated unprivileged identity, isolated filesystem, network isolation, syscall restrictions (or a maintained container/VM boundary), resource limits, and adversarial escape tests are in place.

Tool handlers are synchronous. The registry's duration budget is checked after return and is not a hard interrupt for arbitrary in-process handlers; handlers must enforce their own I/O deadlines or run in a separate worker process.

## Integration strategy

The framework is deliberately additive. Existing chat, document indexing, FTS5, memory, and cloud inference paths remain unchanged. The next integration step should adapt existing document retrieval and memory recall functions as agents, then route selected requests through the orchestrator behind a feature flag.
