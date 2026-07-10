"""
Shared, cross-domain Pydantic schemas: the error envelope returned by
the global exception handler, and a generic pagination wrapper reused
by every list endpoint (integrations, api keys, webhooks, deliveries).
"""

from typing import Generic, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class PaginationMeta(BaseModel):
    total: int
    limit: int
    offset: int


class PaginatedResponse(BaseModel, Generic[T]):
    items: list[T]
    meta: PaginationMeta
