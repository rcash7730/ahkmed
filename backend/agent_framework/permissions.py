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
