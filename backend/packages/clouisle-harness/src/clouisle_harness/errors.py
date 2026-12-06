"""Typed failures of the harness.

Product failures keep propagating to the caller (a harness never swallows
them); these classes only name the boundary conditions the core itself
classifies.
"""

from __future__ import annotations


class HarnessError(Exception):
    """Base class for harness-owned failures."""


class ConfigurationError(HarnessError, ValueError):
    """Invalid components, duplicate tools or an unusable run request."""


class ContextOverflowError(HarnessError):
    """The provider rejected the request for input-window size.

    ``retryable`` is false for local preflight guards (a smaller view cannot
    help) and true only for a real provider input-overflow rejection.
    """

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class ContextBudgetExceeded(HarnessError):
    """A context strategy cannot fit protected content in its budget."""


class CheckpointError(HarnessError):
    """A checkpoint is missing, incompatible or no longer resumable."""


class PluginError(HarnessError):
    """A configured plugin cannot be discovered, loaded or validated."""


__all__ = [
    "CheckpointError",
    "ConfigurationError",
    "ContextBudgetExceeded",
    "ContextOverflowError",
    "HarnessError",
    "PluginError",
]
