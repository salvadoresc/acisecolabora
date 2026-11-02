from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Document, DocumentPermission, User, Workspace, WorkspaceMember
from app.schemas import DocumentRole

ROLE_LEVEL = {"read": 1, "edit": 2, "admin": 3}


def require_workspace_access(db: Session, user: User, workspace_id: int, manager_only: bool = False) -> Workspace:
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")
    if workspace.owner_id == user.id:
        return workspace
    membership = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user.id,
            WorkspaceMember.status == "active",
        )
    )
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")
    if manager_only:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Manager access required")
    return workspace


def require_document_access(
    db: Session, user: User, workspace_id: int, document_id: int, min_role: DocumentRole
) -> tuple[Document, DocumentRole]:
    workspace = require_workspace_access(db, user, workspace_id)
    document = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.workspace_id == workspace_id,
            Document.deleted_at.is_(None),
        )
    )
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    if workspace.owner_id == user.id:
        return document, "admin"
    grant = db.scalar(
        select(DocumentPermission).where(
            DocumentPermission.document_id == document.id,
            DocumentPermission.user_id == user.id,
        )
    )
    if grant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    if ROLE_LEVEL[grant.role] < ROLE_LEVEL[min_role]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Document permission required")
    return document, grant.role
