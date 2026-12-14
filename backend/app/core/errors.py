"""Error hierarchy. Every failure in AURA is represented by one of these types."""

from __future__ import annotations

from typing import Any


class AuraError(Exception):
    """Base class. ``code`` is a stable machine-readable identifier."""

    code: str = "aura_error"
    http_status: int = 500

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class ConfigurationError(AuraError):
    code = "configuration_error"


class NotFoundError(AuraError):
    code = "not_found"
    http_status = 404


class ConflictError(AuraError):
    code = "conflict"
    http_status = 409


class ValidationFailure(AuraError):
    code = "validation_failed"
    http_status = 422


class CapabilityUnsupported(AuraError):
    """A component (model, provider, computer session, ...) cannot do what was asked.

    Layer-neutral base: catch this to handle any unsupported capability. Layers raise
    their own subclass (``LLMCapabilityUnsupported``, ``ComputerCapabilityUnsupported``)
    so that, e.g., the LLM router's ``except LLMError`` fallback never sees computer errors.
    """

    code = "capability_unsupported"
    http_status = 501


# --- security ---
class SecurityError(AuraError):
    code = "security_error"
    http_status = 403


class PermissionDenied(SecurityError):
    code = "permission_denied"


class PathOutsideSandbox(PermissionDenied):
    code = "path_outside_sandbox"


class CommandNotAllowed(PermissionDenied):
    code = "command_not_allowed"


class ApprovalRequired(SecurityError):
    code = "approval_required"


class EmergencyStopActive(SecurityError):
    code = "emergency_stop_active"
    http_status = 423


# --- LLM ---
class LLMError(AuraError):
    code = "llm_error"
    http_status = 502
    retryable: bool = False


class ProviderNotConfigured(LLMError):
    code = "provider_not_configured"
    http_status = 503


class AuthenticationFailed(LLMError):
    code = "llm_auth_failed"
    http_status = 401


class RateLimited(LLMError):
    code = "llm_rate_limited"
    http_status = 429
    retryable = True

    def __init__(self, message: str, *, retry_after_s: float | None = None, **kw: Any) -> None:
        super().__init__(message, **kw)
        self.retry_after_s = retry_after_s


class ProviderUnavailable(LLMError):
    code = "llm_provider_unavailable"
    retryable = True


class LLMTimeout(LLMError):
    code = "llm_timeout"
    http_status = 504
    retryable = True


class ContextOverflow(LLMError):
    code = "llm_context_overflow"
    http_status = 413


class InvalidModelOutput(LLMError):
    code = "llm_invalid_output"
    retryable = True


class BillingRequired(LLMError):
    """HTTP 402: the account needs credits / pay-as-you-go. Not retryable."""

    code = "billing_required"
    http_status = 402
    retryable = False


class LLMCapabilityUnsupported(LLMError, CapabilityUnsupported):
    """The model/provider does not support the requested operation (tools, vision, embeddings...)."""

    code = "llm_capability_unsupported"
    http_status = 501


class NoProviderAvailable(LLMError):
    code = "llm_no_provider_available"
    http_status = 503


# --- tools / computer ---
class ToolError(AuraError):
    code = "tool_error"


class ToolNotFound(ToolError, NotFoundError):
    code = "tool_not_found"
    http_status = 404


class ToolTimeout(ToolError):
    code = "tool_timeout"
    http_status = 504


class ToolInputInvalid(ToolError, ValidationFailure):
    code = "tool_input_invalid"
    http_status = 422


class ComputerError(ToolError):
    code = "computer_error"


class ElementNotFound(ComputerError):
    code = "element_not_found"


class BackendUnavailable(ComputerError):
    code = "backend_unavailable"
    http_status = 503


class ComputerCapabilityUnsupported(ComputerError, CapabilityUnsupported):
    """The computer session/backend cannot perform this action (e.g. desktop input on macOS)."""

    code = "computer_capability_unsupported"
    http_status = 501


# --- runtime ---
class TaskError(AuraError):
    code = "task_error"


class InvalidStateTransition(TaskError, ConflictError):
    code = "invalid_state_transition"
    http_status = 409


class BudgetExceeded(TaskError):
    code = "budget_exceeded"


class TaskCancelled(TaskError):
    code = "task_cancelled"
