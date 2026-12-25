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


## Host provisioning and adversarial verification

Review \`scripts/provision_python_sandbox.sh\` before running it as root. It installs nsjail only from configured APT repositories, installs debootstrap, creates a minimal Debian Bookworm rootfs, mounts it read-only at \`/srv/ahkmed-python-rootfs\`, and persists that bind mount in \`/etc/fstab\`. It refuses to overwrite a non-empty existing rootfs. It changes host packages, mount configuration, and boot-time mount configuration.

Set \`AHKMED_NSJAIL_PATH\` and \`AHKMED_PYTHON_ROOTFS\` in the Ahkmed service environment. The integration suite is skipped unless explicitly enabled with \`AHKMED_RUN_SANDBOX_INTEGRATION=1\`; it tests basic execution, host-file invisibility, loopback network isolation, wall-clock termination, output caps, and temporary filesystem behavior. Run it as the same service identity with the same kernel namespace permissions as the application. A passing unit suite alone does not establish OS isolation.

Keep \`python.execute\` ungranted and the worker unavailable to untrusted callers until the host integration suite and additional deployment-specific escape testing pass. If the host kernel or nsjail build cannot establish the requested namespaces, the worker must remain disabled.


## Ahkmed nsjail fork integration

Build the pinned fork with `scripts/build_ahkmed_nsjail.sh`. The script verifies commit `dd41ddd0b8df31fa8da8897a3603acc40d45aaae` and installs the executable under `~/.local/bin/nsjail-ahkmed` by default. Set `AHKMED_NSJAIL_PATH` to that executable and `AHKMED_PYTHON_ROOTFS` to the administrator-provisioned rootfs in the Ahkmed service environment.

The provisioner uses the configured nsjail binary rather than installing a separate distribution nsjail package. Review it before running as root because it installs host prerequisites and configures a read-only rootfs bind mount persisted in `/etc/fstab`.

The worker maps inside UID/GID 65534 to subordinate host IDs using `AHKMED_NSJAIL_UID_MAPPING` and `AHKMED_NSJAIL_GID_MAPPING` (defaults `65534:100000:1`). Configure these values to match the service host's `/etc/subuid` and `/etc/subgid`. nsjail 3.6 creates a network namespace by default; the worker keeps loopback down with `--iface_no_lo` and does not pass the unsupported `--clone_newnet` option. The `--rlimit_fsize` value is in megabytes.

The worker remains fail-closed. Do not grant `python.execute` or expose it to untrusted callers until the integration and adversarial tests pass on the actual deployment host.
