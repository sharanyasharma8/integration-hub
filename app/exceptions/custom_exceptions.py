"""
Domain-level exception hierarchy.

Services raise these instead of raising HTTPException directly. This
keeps business logic framework-agnostic (a service should not know it
is being called from an HTTP route) and lets the exception handler
middleware (app/middleware/exception_handlers.py) map each exception
type to the appropriate HTTP status code and a consistent JSON error
envelope in exactly one place.
"""


class AppException(Exception):
    """Base class for all domain exceptions in IntegrationHub."""

    status_code: int = 500
    error_code: str = "internal_error"

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


# ---------------------------------------------------------------------------
# Generic 4xx family
# ---------------------------------------------------------------------------


class NotFoundError(AppException):
    status_code = 404
    error_code = "not_found"


class ConflictError(AppException):
    status_code = 409
    error_code = "conflict"


class ValidationAppError(AppException):
    status_code = 422
    error_code = "validation_error"


class UnauthorizedError(AppException):
    status_code = 401
    error_code = "unauthorized"


class ForbiddenError(AppException):
    status_code = 403
    error_code = "forbidden"


# ---------------------------------------------------------------------------
# Auth-specific
# ---------------------------------------------------------------------------


class InvalidCredentialsError(UnauthorizedError):
    error_code = "invalid_credentials"


class InvalidTokenError(UnauthorizedError):
    error_code = "invalid_token"


class TokenExpiredError(UnauthorizedError):
    error_code = "token_expired"


class UserAlreadyExistsError(ConflictError):
    error_code = "user_already_exists"


# ---------------------------------------------------------------------------
# Integration-specific
# ---------------------------------------------------------------------------


class IntegrationNotFoundError(NotFoundError):
    error_code = "integration_not_found"


class IntegrationDisabledError(ForbiddenError):
    error_code = "integration_disabled"


# ---------------------------------------------------------------------------
# API key-specific
# ---------------------------------------------------------------------------


class APIKeyNotFoundError(NotFoundError):
    error_code = "api_key_not_found"


class InvalidAPIKeyError(UnauthorizedError):
    error_code = "invalid_api_key"


# ---------------------------------------------------------------------------
# Webhook-specific
# ---------------------------------------------------------------------------


class WebhookNotFoundError(NotFoundError):
    error_code = "webhook_not_found"


class WebhookDeliveryNotFoundError(NotFoundError):
    error_code = "webhook_delivery_not_found"
