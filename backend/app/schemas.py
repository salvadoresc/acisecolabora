from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    account_type: Literal["manager", "collaborator"]


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    account_type: Literal["manager", "collaborator"]


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class WorkspaceResponse(BaseModel):
    id: int
    name: str
    owner_id: int
    created_at: datetime
    role: Literal["manager", "collaborator"]


class MemberAdd(BaseModel):
    email: EmailStr


class MemberResponse(BaseModel):
    user_id: int
    email: EmailStr
    account_type: Literal["manager", "collaborator"]
    status: Literal["active", "inactive"]
