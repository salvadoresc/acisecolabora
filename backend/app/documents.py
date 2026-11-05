from datetime import datetime, timezone
from difflib import unified_diff
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, func, select, update
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.collaboration import notify_document_changed
from app.authorization import lock_workspace, require_document_access, require_workspace_access
from app.database import get_db
from app.models import AuditLog, Document, DocumentPermission, DocumentVersion, User, Workspace, WorkspaceMember
from app.schemas import (
    DocumentCreate,
    DocumentResponse,
    DocumentRole,
    DocumentUpdate,
    DiffResponse,
    PermissionByEmail,
    PermissionResponse,
    PermissionSet,
    RestoreRequest,
    UserSuggestion,
    VersionResponse,
    VersionSummary,
)

router = APIRouter(prefix="/workspaces/{workspace_id}/documents", tags=["documents"])


def document_response(document: Document, role: DocumentRole) -> DocumentResponse:
    return DocumentResponse(
        id=document.id,
        workspace_id=document.workspace_id,
        title=document.title,
        content=document.current_content,
        created_by=document.created_by,
        revision=document.revision,
        created_at=document.created_at,
        updated_at=document.updated_at,
        role=role,
    )


def clean_title(title: str) -> str:
    title = title.strip()
    if not title:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Title is required")
    return title


def version_summary(version: DocumentVersion, author_email: str | None) -> VersionSummary:
    return VersionSummary(
        id=version.id,
        version_number=version.version_number,
        author_id=version.author_id,
        author_label=author_email or "Usuario no disponible",
        created_at=version.created_at,
        source_version_id=version.source_version_id,
    )


def version_response(version: DocumentVersion, author_email: str | None) -> VersionResponse:
    return VersionResponse(**version_summary(version, author_email).model_dump(), content=version.content)


def save_revision(
    db: Session,
    document: Document,
    user: User,
    expected_revision: int,
    changes: dict,
    action: str,
    source_version_id: int | None = None,
) -> None:
    if document.revision != expected_revision:
        raise HTTPException(status.HTTP_409_CONFLICT, "Document changed; reload before saving")
    result = db.execute(
        update(Document)
        .where(
            Document.id == document.id,
            Document.workspace_id == document.workspace_id,
            Document.revision == expected_revision,
            Document.deleted_at.is_(None),
        )
        .values(**changes, revision=Document.revision + 1, updated_at=func.now())
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Document changed; reload before saving")
    db.refresh(document)
    next_number = db.scalar(
        select(func.max(DocumentVersion.version_number)).where(DocumentVersion.document_id == document.id)
    ) or 0
    db.add(
        DocumentVersion(
            document_id=document.id,
            version_number=next_number + 1,
            content=document.current_content,
            author_id=user.id,
            source_version_id=source_version_id,
        )
    )
    db.add(
        AuditLog(
            workspace_id=document.workspace_id,
            actor_id=user.id,
            action=action,
            resource_type="document",
            resource_id=document.id,
        )
    )
    db.commit()
    db.refresh(document)


@router.get("", response_model=list[DocumentResponse])
def list_documents(
    workspace_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[DocumentResponse]:
    workspace = require_workspace_access(db, user, workspace_id)
    if workspace.owner_id == user.id:
        documents = db.scalars(
            select(Document).where(Document.workspace_id == workspace_id, Document.deleted_at.is_(None)).order_by(Document.id)
        ).all()
        return [document_response(document, "admin") for document in documents]
    rows = db.execute(
        select(Document, DocumentPermission.role)
        .join(DocumentPermission, DocumentPermission.document_id == Document.id)
        .where(
            Document.workspace_id == workspace_id,
            Document.deleted_at.is_(None),
            DocumentPermission.user_id == user.id,
        )
        .order_by(Document.id)
    ).all()
    return [document_response(document, role) for document, role in rows]


@router.post("", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
def create_document(
    workspace_id: int,
    request: DocumentCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DocumentResponse:
    require_workspace_access(db, user, workspace_id, manager_only=True)
    document = Document(
        workspace_id=workspace_id,
        title=clean_title(request.title),
        current_content=request.content,
        created_by=user.id,
        revision=1,
    )
    db.add(document)
    db.flush()
    db.add(DocumentVersion(document_id=document.id, version_number=1, content=document.current_content, author_id=user.id))
    db.add(AuditLog(workspace_id=workspace_id, actor_id=user.id, action="document.create", resource_type="document", resource_id=document.id))
    db.commit()
    db.refresh(document)
    return document_response(document, "admin")


@router.get("/{document_id}", response_model=DocumentResponse)
def get_document(
    workspace_id: int,
    document_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DocumentResponse:
    document, role = require_document_access(db, user, workspace_id, document_id, "read")
    return document_response(document, role)


@router.patch("/{document_id}", response_model=DocumentResponse)
def update_document(
    workspace_id: int,
    document_id: int,
    request: DocumentUpdate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DocumentResponse:
    document, role = require_document_access(db, user, workspace_id, document_id, "edit")
    changes: dict = {}
    if request.title is not None:
        changes["title"] = clean_title(request.title)
    if request.content is not None:
        changes["current_content"] = request.content
    save_revision(db, document, user, request.expected_revision, changes, "document.edit")
    notify_document_changed(workspace_id, document_id, user.id)
    return document_response(document, role)


@router.get("/{document_id}/versions", response_model=list[VersionSummary])
def list_versions(
    workspace_id: int,
    document_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[VersionSummary]:
    require_document_access(db, user, workspace_id, document_id, "read")
    rows = db.execute(
        select(DocumentVersion, User.email)
        .outerjoin(User, User.id == DocumentVersion.author_id)
        .where(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version_number)
    ).all()
    return [version_summary(version, author_email) for version, author_email in rows]


@router.get("/{document_id}/versions/{version_id}", response_model=VersionResponse)
def get_version(
    workspace_id: int,
    document_id: int,
    version_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> VersionResponse:
    require_document_access(db, user, workspace_id, document_id, "read")
    row = db.execute(
        select(DocumentVersion, User.email)
        .outerjoin(User, User.id == DocumentVersion.author_id)
        .where(DocumentVersion.id == version_id, DocumentVersion.document_id == document_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Version not found")
    version, author_email = row
    return version_response(version, author_email)


@router.get("/{document_id}/diff", response_model=DiffResponse)
def compare_versions(
    workspace_id: int,
    document_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    from_version: Annotated[int, Query(alias="from", ge=1)],
    to_version: Annotated[int, Query(alias="to", ge=1)],
) -> DiffResponse:
    require_document_access(db, user, workspace_id, document_id, "read")
    versions = db.scalars(
        select(DocumentVersion).where(
            DocumentVersion.document_id == document_id,
            DocumentVersion.version_number.in_([from_version, to_version]),
        )
    ).all()
    by_number = {version.version_number: version for version in versions}
    if from_version not in by_number or to_version not in by_number:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Version not found")
    before = by_number[from_version].content.splitlines(keepends=True)
    after = by_number[to_version].content.splitlines(keepends=True)
    diff = "".join(unified_diff(before, after, fromfile=f"version-{from_version}", tofile=f"version-{to_version}"))
    return DiffResponse(from_version=from_version, to_version=to_version, diff=diff)


@router.post("/{document_id}/restore/{version_id}", response_model=DocumentResponse)
def restore_version(
    workspace_id: int,
    document_id: int,
    version_id: int,
    request: RestoreRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DocumentResponse:
    document, role = require_document_access(db, user, workspace_id, document_id, "edit")
    version = db.scalar(
        select(DocumentVersion).where(DocumentVersion.id == version_id, DocumentVersion.document_id == document_id)
    )
    if version is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Version not found")
    save_revision(
        db, document, user, request.expected_revision,
        {"current_content": version.content}, "document.restore", source_version_id=version.id,
    )
    notify_document_changed(workspace_id, document_id, user.id)
    return document_response(document, role)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    workspace_id: int,
    document_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    document, _ = require_document_access(db, user, workspace_id, document_id, "admin")
    document.deleted_at = datetime.now(timezone.utc)
    db.add(AuditLog(workspace_id=workspace_id, actor_id=user.id, action="document.delete", resource_type="document", resource_id=document.id))
    db.commit()


@router.get("/{document_id}/permissions", response_model=list[PermissionResponse])
def list_permissions(
    workspace_id: int,
    document_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[PermissionResponse]:
    require_document_access(db, user, workspace_id, document_id, "admin")
    rows = db.execute(
        select(DocumentPermission, User)
        .join(User, User.id == DocumentPermission.user_id)
        .where(DocumentPermission.document_id == document_id)
        .order_by(User.email)
    ).all()
    return [PermissionResponse(user_id=grant.user_id, email=account.email, role=grant.role) for grant, account in rows]


@router.get("/{document_id}/permissions/search", response_model=list[UserSuggestion])
def search_eligible_members(
    workspace_id: int,
    document_id: int,
    email: Annotated[str, Query(min_length=3, max_length=320)],
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[UserSuggestion]:
    require_document_access(db, user, workspace_id, document_id, "admin")
    workspace = db.get(Workspace, workspace_id)
    prefix = email.strip().lower()
    if len(prefix) < 3:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Enter at least three characters")
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    accounts = db.scalars(
        select(User)
        .join(WorkspaceMember, and_(WorkspaceMember.user_id == User.id, WorkspaceMember.workspace_id == workspace_id))
        .outerjoin(DocumentPermission, and_(DocumentPermission.user_id == User.id, DocumentPermission.document_id == document_id))
        .where(
            User.id != workspace.owner_id,
            WorkspaceMember.status == "active",
            DocumentPermission.id.is_(None),
            User.email.ilike(f"{escaped}%", escape="\\"),
        )
        .order_by(User.email)
        .limit(10)
    ).all()
    return [UserSuggestion(id=account.id, email=account.email) for account in accounts]


@router.put("/{document_id}/permissions/by-email", response_model=PermissionResponse)
def set_permission_by_email(
    workspace_id: int,
    document_id: int,
    request: PermissionByEmail,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> PermissionResponse:
    require_document_access(db, user, workspace_id, document_id, "admin")
    account = db.scalar(select(User).where(User.email == str(request.email).lower()))
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Active workspace member not found")
    return set_permission(workspace_id, document_id, account.id, PermissionSet(role=request.role), user, db)


@router.put("/{document_id}/permissions/{target_id}", response_model=PermissionResponse)
def set_permission(
    workspace_id: int,
    document_id: int,
    target_id: int,
    request: PermissionSet,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> PermissionResponse:
    require_document_access(db, user, workspace_id, document_id, "admin")
    workspace = lock_workspace(db, workspace_id)
    require_document_access(db, user, workspace_id, document_id, "admin")
    account = db.scalar(
        select(User)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(
            User.id == target_id,
            User.id != workspace.owner_id,
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.status == "active",
        )
    )
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Active workspace member not found")
    grant = db.scalar(select(DocumentPermission).where(DocumentPermission.document_id == document_id, DocumentPermission.user_id == target_id))
    if grant is not None and grant.role == request.role:
        return PermissionResponse(user_id=target_id, email=account.email, role=grant.role)
    if grant is None:
        grant = DocumentPermission(document_id=document_id, user_id=target_id, role=request.role)
        db.add(grant)
        action = "permission.grant"
    else:
        grant.role = request.role
        action = "permission.update"
    db.flush()
    db.add(AuditLog(workspace_id=workspace_id, actor_id=user.id, action=action, resource_type="document_permission", resource_id=grant.id))
    db.commit()
    return PermissionResponse(user_id=target_id, email=account.email, role=request.role)


@router.delete("/{document_id}/permissions/{target_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_permission(
    workspace_id: int,
    document_id: int,
    target_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    require_document_access(db, user, workspace_id, document_id, "admin")
    grant = db.scalar(select(DocumentPermission).where(DocumentPermission.document_id == document_id, DocumentPermission.user_id == target_id))
    if grant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Permission not found")
    db.add(AuditLog(workspace_id=workspace_id, actor_id=user.id, action="permission.revoke", resource_type="document_permission", resource_id=grant.id))
    db.delete(grant)
    db.commit()
