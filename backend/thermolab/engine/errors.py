from __future__ import annotations

from dataclasses import dataclass, field


class ModelError(Exception):
    """The engineering model is invalid or cannot be solved as defined."""

    def __init__(self, code: str, message: str, refs: list[str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.refs = refs or []


class SolverError(Exception):
    """The numerical solution failed (singular system, non-convergence, non-finite values)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class Cancelled(Exception):
    """A long solve was stopped on request (its `should_cancel` hook returned True). Nothing is stored."""


@dataclass
class Issue:
    severity: str  # error | warning | info
    code: str
    message: str
    path: str | None = None  # dotted path into the project document, for UI highlighting
    refs: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"severity": self.severity, "code": self.code, "message": self.message, "path": self.path, "refs": self.refs}
