# Phase C — Agent framework foundation

This change adds a framework layer without changing the existing chat route or database schema.

## Components

- `AgentOrchestrator`: deterministic intent routing, preferred-agent selection, and fallback.
- Specialized agent adapters: general, knowledge, memory, coding, and research.
- `ToolRegistry`: unique tool registration and capability-checked execution.
- `PermissionManager`: per-principal grants, revocation, and one-shot explicit approvals.
- `PythonSandbox`: isolated subprocess, temporary working directory, import/name policy, CPU/address-space/file-size/file-descriptor limits, timeout, and bounded output.

## Security boundary

The Python runner is a best-effort local execution boundary, **not a hardened security sandbox**. Python AST restrictions and subprocess resource limits reduce accidental access and resource abuse, but do not replace a dedicated unprivileged OS account, namespaces/seccomp, containers, or a VM. Do not expose arbitrary untrusted code execution to remote clients. Keep the Python tool disabled unless a trusted local operator explicitly enables it.

Tool handlers are synchronous. Their timeout is checked after return and therefore is not a hard interrupt for arbitrary in-process handlers; handlers must enforce their own I/O deadlines or run in a separate worker process.

## Integration strategy

The framework is deliberately additive. Existing chat, document indexing, FTS5, memory, and cloud inference paths remain unchanged. The next integration step should adapt existing document retrieval and memory recall functions as agents, then route selected requests through the orchestrator behind a feature flag.
