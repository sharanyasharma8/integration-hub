"""
Pydantic schemas for the User resource.

Kept separate from app/models/user.py deliberately: the API's public
contract (what fields a client sends/receives) must be free to differ
from the database's internal shape. UserResponse, for instance, must
never include hashed_password — that separation is enforced here at
the type level, not by remembering to exclude a field ad hoc.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserBase(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=255)


class UserResponse(UserBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    is_active: bool
    created_at: datetime
