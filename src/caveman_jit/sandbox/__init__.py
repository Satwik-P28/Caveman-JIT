"""Sandbox and capability security public API."""

from .capabilities import Capability, PathSecurityError, SafePathResolver
from .isolation import (
    IsolationProbe,
    IsolationStatus,
    SandboxedExecutor,
    SandboxExecutionError,
    SandboxResult,
    SandboxUnavailableError,
)
from .prompt_guard import quarantine_external_text

__all__ = [
    "Capability",
    "IsolationProbe",
    "IsolationStatus",
    "PathSecurityError",
    "SafePathResolver",
    "SandboxExecutionError",
    "SandboxResult",
    "SandboxUnavailableError",
    "SandboxedExecutor",
    "quarantine_external_text",
]
