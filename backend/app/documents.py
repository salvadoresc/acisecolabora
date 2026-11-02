from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.authorization import require_document_access, require_workspace_access
from app.database import get_db
from app.models import AuditLog, Document, DocumentPermission, User, WorkspaceMember
from app.schemas import (
    DocumentCreate,
    DocumentResponse,
    DocumentRole,
    DocumentUpdate,
    PermissionResponse,
    PermissionSet,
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
    if document.revision != request.expected_revision:
        raise HTTPException(status.HTTP_409_CONFLICT, "Document changed; reload before saving")
    values: dict = {"revision": Document.revision + 1, "updated_at": func.now()}
    if request.title is not None:
        values["title"] = clean_title(request.title)
    if request.content is not None:
        values["current_content"] = request.content
    result = db.execute(
        update(Document)
        .where(
            Document.id == document_id,
            Document.workspace_id == workspace_id,
            Document.revision == request.expected_revision,
            Document.deleted_at.is_(None),
        )
        .values(**values)
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Document changed; reload before saving")
    db.add(AuditLog(workspace_id=workspace_id, actor_id=user.id, action="document.edit", resource_type="document", resource_id=document_id))
    db.commit()
    db.refresh(document)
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
    account = db.scalar(
        select(User)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(
            User.id == target_id,
            User.account_type == "collaborator",
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.status == "active",
        )
    )
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Active collaborator not found")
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
