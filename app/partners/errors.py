"""Typed failures shared by partner HTTP clients and adapters."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class PartnerFailureClassification(str, Enum):
    TRANSIENT = "transient"
    RATE_LIMITED = "rate_limited"
    AUTHENTICATION_FAILURE = "authentication_failure"
    AUTHORIZATION_FAILURE = "authorization_failure"
    MALFORMED_RESPONSE = "malformed_response"
    PERMANENT_SCHEMA_ERROR = "permanent_schema_error"
    HTTP_ERROR = "http_error"
    INVALID_CONFIGURATION = "invalid_configuration"


@dataclass(eq=False)
class PartnerError(Exception):
    message: str
    classification: PartnerFailureClassification
    status_code: int | None = None
    retry_after_seconds: float | None = None

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message)


class PartnerTransportError(PartnerError):
    """A transport or HTTP response failure safe to expose to orchestration."""


class PartnerMalformedResponseError(PartnerError):
    """The partner response cannot be consumed as bounded JSON."""


class PartnerPayloadError(PartnerError):
    """The partner document has an invalid envelope or record container."""


class UnsupportedPartnerSchemaError(PartnerError):
    """The partner schema version is not supported by this adapter."""


def malformed_payload(message: str) -> PartnerPayloadError:
    return PartnerPayloadError(
        message=message,
        classification=PartnerFailureClassification.MALFORMED_RESPONSE,
    )
