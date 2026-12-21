"""Explicit capability checks for agents and tools."""
from dataclasses import dataclass, field
from typing import Iterable


class PermissionDenied(PermissionError):
    """Raised when a principal lacks a required capability."""


@dataclass
class PermissionManager:
    grants: dict = field(default_factory=dict)
    approvals: set = field(default_factory=set)

    def grant(self, principal: str, *capabilities: str) -> None:
        if not principal or any(not c for c in capabilities):
            raise ValueError("Principal and capabilities must be non-empty")
        self.grants.setdefault(principal, set()).update(capabilities)

    def revoke(self, principal: str, *capabilities: str) -> None:
        current = self.grants.setdefault(principal, set())
        if capabilities:
            current.difference_update(capabilities)
        else:
            current.clear()

    def approve(self, principal: str, capability: str) -> None:
        self.approvals.add((principal, capability))

    def check(self, principal: str, capability: str, *, approval_required: bool = False) -> None:
        if capability not in self.grants.get(principal, set()):
            raise PermissionDenied(f"{principal!r} lacks capability {capability!r}")
        if approval_required and (principal, capability) not in self.approvals:
            raise PermissionDenied(f"Explicit approval required for {capability!r}")

    def require(self, principal: str, capability: str, *, approval_required: bool = False):
        self.check(principal, capability, approval_required=approval_required)
        if approval_required:
            self.approvals.discard((principal, capability))
