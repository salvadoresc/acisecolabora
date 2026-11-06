from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    account_type: Literal["manager", "collaborator"]


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    account_type: Literal["manager", "collaborator"]


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class WorkspaceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)


class WorkspaceResponse(BaseModel):
    id: int
    name: str
    owner_id: int
    created_at: datetime
    role: Literal["manager", "collaborator"]


class MemberAdd(BaseModel):
    email: EmailStr


class MemberCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=12, max_length=128)


class MemberResponse(BaseModel):
    user_id: int
    email: EmailStr
    account_type: Literal["manager", "collaborator"]
    status: Literal["active", "inactive"]


class UserSuggestion(BaseModel):
    id: int
    email: EmailStr


DocumentRole = Literal["read", "edit", "admin"]


class DocumentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    content: str = Field(default="", max_length=1_000_000)


class DocumentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    content: str | None = Field(default=None, max_length=1_000_000)

    @model_validator(mode="after")
    def require_change(self) -> "DocumentUpdate":
        if self.title is None and self.content is None:
            raise ValueError("Provide title or content")
        return self


class DocumentResponse(BaseModel):
    id: int
    workspace_id: int
    title: str
    content: str
    created_by: int
    revision: int
    created_at: datetime
    updated_at: datetime
    role: DocumentRole


class PermissionSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: DocumentRole


class PermissionByEmail(PermissionSet):
    email: EmailStr


class PermissionResponse(BaseModel):
    user_id: int
    email: EmailStr
    role: DocumentRole


class VersionSummary(BaseModel):
    id: int
    version_number: int
    author_id: int
    author_label: str
    created_at: datetime
    source_version_id: int | None


class VersionResponse(VersionSummary):
    content: str


class DiffResponse(BaseModel):
    from_version: int
    to_version: int
    diff: str


class RestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)


class AuditResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workspace_id: int
    actor_id: int
    action: str
    resource_type: str
    resource_id: int
    created_at: datetime
