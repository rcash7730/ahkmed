"""Thread-safe capability grants and one-shot approval checks."""
from dataclasses import dataclass, field
from threading import RLock


class PermissionDenied(PermissionError):
    """Raised when a principal lacks a required capability."""


@dataclass
class PermissionManager:
    grants: dict = field(default_factory=dict)
    approvals: set = field(default_factory=set)
    _lock: RLock = field(default_factory=RLock, init=False, repr=False, compare=False)

    def grant(self, principal: str, *capabilities: str) -> None:
        if not isinstance(principal, str) or not principal.strip() or any(
            not isinstance(capability, str) or not capability.strip()
            for capability in capabilities
        ):
            raise ValueError("Principal and capabilities must be non-empty strings")
        with self._lock:
            self.grants.setdefault(principal, set()).update(capabilities)

    def revoke(self, principal: str, *capabilities: str) -> None:
        with self._lock:
            current = self.grants.setdefault(principal, set())
            if capabilities:
                current.difference_update(capabilities)
            else:
                current.clear()
            self.approvals = {
                item for item in self.approvals
                if item[0] != principal or (capabilities and item[1] not in capabilities)
            }

    def approve(self, principal: str, capability: str) -> None:
        if not isinstance(principal, str) or not principal.strip():
            raise ValueError("Principal must be a non-empty string")
        if not isinstance(capability, str) or not capability.strip():
            raise ValueError("Capability must be a non-empty string")
        with self._lock:
            if capability not in self.grants.get(principal, set()):
                raise PermissionDenied(f"{principal!r} lacks capability {capability!r}")
            self.approvals.add((principal, capability))

    def check(self, principal: str, capability: str, *, approval_required: bool = False) -> None:
        with self._lock:
            if capability not in self.grants.get(principal, set()):
                raise PermissionDenied(f"{principal!r} lacks capability {capability!r}")
            if approval_required and (principal, capability) not in self.approvals:
                raise PermissionDenied(f"Explicit approval required for {capability!r}")

    def require(self, principal: str, capability: str, *, approval_required: bool = False):
        # Check and consume approval atomically: two concurrent requests cannot
        # both spend the same one-shot approval.
        with self._lock:
            self.check(principal, capability, approval_required=approval_required)
            if approval_required:
                self.approvals.discard((principal, capability))



class SQLitePermissionManager:
    """SQLite-backed grants and expiring, single-use approval tokens."""

    def __init__(self, connection_factory=None, *, approval_ttl_seconds=300):
        if connection_factory is None:
            from backend.agent6_storage import connection
            connection_factory = connection
        self._connection = connection_factory
        self.approval_ttl_seconds = max(1, int(approval_ttl_seconds))

    def grant(self, principal, *capabilities, granted_by="system"):
        import time
        if not isinstance(principal, str) or not principal.strip():
            raise ValueError("Principal must be a non-empty string")
        if not capabilities or any(not isinstance(c, str) or not c.strip() for c in capabilities):
            raise ValueError("At least one non-empty capability is required")
        from backend.agent6_storage import transaction
        conn = self._connection()
        with transaction(conn, immediate=True):
            conn.executemany(
                """INSERT INTO agent_permissions(principal,capability,granted_at,granted_by)
                   VALUES(?,?,?,?)
                   ON CONFLICT(principal,capability) DO UPDATE SET
                     granted_at=excluded.granted_at, granted_by=excluded.granted_by""",
                [(principal, c, time.time(), granted_by) for c in capabilities],
            )

    def revoke(self, principal, *capabilities):
        from backend.agent6_storage import transaction
        conn = self._connection()
        with transaction(conn, immediate=True):
            if capabilities:
                placeholders = ",".join("?" for _ in capabilities)
                conn.execute(
                    f"DELETE FROM agent_permissions WHERE principal=? AND capability IN ({placeholders})",
                    (principal, *capabilities),
                )
                conn.execute(
                    f"DELETE FROM agent_approvals WHERE principal=? AND capability IN ({placeholders})",
                    (principal, *capabilities),
                )
            else:
                conn.execute("DELETE FROM agent_permissions WHERE principal=?", (principal,))
                conn.execute("DELETE FROM agent_approvals WHERE principal=?", (principal,))

    def approve(self, principal, capability):
        import time
        import uuid
        from backend.agent6_storage import transaction
        conn = self._connection()
        now = time.time()
        with transaction(conn, immediate=True):
            if not conn.execute(
                "SELECT 1 FROM agent_permissions WHERE principal=? AND capability=?",
                (principal, capability),
            ).fetchone():
                raise PermissionDenied(f"{principal!r} lacks capability {capability!r}")
            conn.execute("DELETE FROM agent_approvals WHERE expires_at<=?", (now,))
            token = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO agent_approvals(id,principal,capability,created_at,expires_at) VALUES(?,?,?,?,?)",
                (token, principal, capability, now, now + self.approval_ttl_seconds),
            )
            return token

    def check(self, principal, capability, *, approval_required=False):
        import time
        conn = self._connection()
        if not conn.execute(
            "SELECT 1 FROM agent_permissions WHERE principal=? AND capability=?",
            (principal, capability),
        ).fetchone():
            raise PermissionDenied(f"{principal!r} lacks capability {capability!r}")
        if approval_required and not conn.execute(
            "SELECT 1 FROM agent_approvals WHERE principal=? AND capability=? AND expires_at>?",
            (principal, capability, time.time()),
        ).fetchone():
            raise PermissionDenied(f"Explicit, unexpired approval required for {capability!r}")

    def pending_approvals(self, principal=None):
        import time
        from backend.agent6_storage import transaction
        conn = self._connection()
        now = time.time()
        with transaction(conn, immediate=True):
            conn.execute("DELETE FROM agent_approvals WHERE expires_at<=?", (now,))
            if principal is None:
                rows = conn.execute(
                    "SELECT id,principal,capability,created_at,expires_at FROM agent_approvals WHERE expires_at>? ORDER BY created_at",
                    (now,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id,principal,capability,created_at,expires_at FROM agent_approvals WHERE principal=? AND expires_at>? ORDER BY created_at",
                    (principal, now),
                ).fetchall()
            return [dict(row) for row in rows]

    def require(self, principal, capability, *, approval_required=False):
        import time
        from backend.agent6_storage import transaction
        conn = self._connection()
        now = time.time()
        # BEGIN IMMEDIATE serializes competing consumers. The storage helper
        # uses a savepoint when the caller already owns a transaction.
        with transaction(conn, immediate=True):
            if not conn.execute(
                "SELECT 1 FROM agent_permissions WHERE principal=? AND capability=?",
                (principal, capability),
            ).fetchone():
                raise PermissionDenied(f"{principal!r} lacks capability {capability!r}")
            if approval_required:
                row = conn.execute(
                    """SELECT id FROM agent_approvals
                       WHERE principal=? AND capability=? AND expires_at>?
                       ORDER BY created_at LIMIT 1""",
                    (principal, capability, now),
                ).fetchone()
                if row is None:
                    raise PermissionDenied(f"Explicit, unexpired approval required for {capability!r}")
                conn.execute("DELETE FROM agent_approvals WHERE id=?", (row["id"],))
