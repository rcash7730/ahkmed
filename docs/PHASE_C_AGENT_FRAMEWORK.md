# Phase C — Agent framework foundation

This change adds a framework layer without changing the existing chat route or database schema.

## Components

- `AgentOrchestrator`: deterministic intent routing, preferred-agent selection, and fallback.
- Specialized agent adapters: general, knowledge, memory, coding, and research.
- `ToolRegistry`: unique tool registration and capability-checked execution.
- `PermissionManager`: per-principal grants, revocation, and one-shot explicit approvals.
- `PythonSandbox`: nsjail-backed isolated worker. Execution fails closed unless nsjail and an administrator-provisioned, root-owned, read-only root filesystem are present and verified.

## Security boundary

Python execution is delegated to nsjail, never the application interpreter. The worker requires a dedicated root-owned, read-only rootfs containing only its runtime; it mounts no host application directories, uses an unprivileged UID/GID, disables procfs and loopback networking, provides only a temporary tmpfs scratch directory, and applies address-space, CPU, file-size, descriptor, wall-clock, and bounded-output limits. Execution remains fail-closed until nsjail is installed and the rootfs is mounted read-only. This is defense in depth, not a claim of perfect isolation: keep the worker unexposed to untrusted remote clients until the deployed kernel/runtime configuration has passed adversarial escape tests.

Tool handlers are synchronous. The registry's duration budget is checked after return and is not a hard interrupt for arbitrary in-process handlers; handlers must enforce their own I/O deadlines or run in a separate worker process.

## Integration strategy

The framework is deliberately additive. Existing chat, document indexing, FTS5, memory, and cloud inference paths remain unchanged. The next integration step should adapt existing document retrieval and memory recall functions as agents, then route selected requests through the orchestrator behind a feature flag.
