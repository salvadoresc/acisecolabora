from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, EmailStr
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.authorization import lock_workspace, require_workspace_access, revoke_workspace_grants
from app.database import get_db
from app.models import AuditLog, Notification, User, Workspace, WorkspaceInvitation, WorkspaceMember

router = APIRouter(tags=["inbox"])


class InvitationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr


class InvitationResponse(BaseModel):
    id: int
    workspace_id: int
    workspace_name: str
    invitee_id: int
    invitee_email: EmailStr
    status: Literal["pending", "accepted", "declined", "cancelled"]
    created_at: datetime
    responded_at: datetime | None


class NotificationResponse(BaseModel):
    id: int
    workspace_id: int
    workspace_name: str
    invitation_id: int
    kind: str
    is_read: bool
    created_at: datetime


class InboxResponse(BaseModel):
    invitations: list[InvitationResponse]
    notifications: list[NotificationResponse]


def invitation_response(invitation: WorkspaceInvitation, workspace: Workspace, invitee: User) -> InvitationResponse:
    return InvitationResponse(
        id=invitation.id, workspace_id=workspace.id, workspace_name=workspace.name,
        invitee_id=invitee.id, invitee_email=invitee.email, status=invitation.status,
        created_at=invitation.created_at, responded_at=invitation.responded_at,
    )


def record_event(db: Session, invitation: WorkspaceInvitation, actor_id: int, action: str) -> None:
    db.add(AuditLog(
        workspace_id=invitation.workspace_id, actor_id=actor_id, action=action,
        resource_type="invitation", resource_id=invitation.id,
    ))


def notify(db: Session, invitation: WorkspaceInvitation, user_id: int, kind: str) -> None:
    db.add(Notification(
        user_id=user_id, workspace_id=invitation.workspace_id,
        invitation_id=invitation.id, kind=kind, is_read=False,
    ))


@router.get("/workspaces/{workspace_id}/invitations", response_model=list[InvitationResponse])
def list_sent_invitations(
    workspace_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[InvitationResponse]:
    require_workspace_access(db, user, workspace_id, manager_only=True)
    rows = db.execute(
        select(WorkspaceInvitation, Workspace, User)
        .join(Workspace, Workspace.id == WorkspaceInvitation.workspace_id)
        .join(User, User.id == WorkspaceInvitation.invitee_id)
        .where(WorkspaceInvitation.workspace_id == workspace_id)
        .order_by(WorkspaceInvitation.id.desc()).limit(100)
    ).all()
    return [invitation_response(invitation, workspace, invitee) for invitation, workspace, invitee in rows]


@router.post("/workspaces/{workspace_id}/invitations", response_model=InvitationResponse, status_code=status.HTTP_201_CREATED)
def create_invitation(
    workspace_id: int,
    request: InvitationCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> InvitationResponse:
    workspace = require_workspace_access(db, user, workspace_id, manager_only=True)
    lock_workspace(db, workspace_id)
    invitee = db.scalar(select(User).where(User.email == str(request.email).lower()))
    if invitee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Registered user not found")
    if invitee.id == workspace.owner_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Workspace owner is already a member")
    member = db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == invitee.id))
    if member is not None and member.status == "active":
        raise HTTPException(status.HTTP_409_CONFLICT, "Already a member")
    invitation = WorkspaceInvitation(workspace_id=workspace_id, inviter_id=user.id, invitee_id=invitee.id, status="pending")
    db.add(invitation)
    try:
        db.flush()  # Partial unique index rejects concurrent pending invitations.
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Invitation already pending") from None
    notify(db, invitation, invitee.id, "invitation.received")
    record_event(db, invitation, user.id, "invitation.create")
    db.commit()
    db.refresh(invitation)
    return invitation_response(invitation, workspace, invitee)


@router.post("/workspaces/{workspace_id}/invitations/{invitation_id}/cancel", response_model=InvitationResponse)
def cancel_invitation(
    workspace_id: int,
    invitation_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> InvitationResponse:
    workspace = require_workspace_access(db, user, workspace_id, manager_only=True)
    lock_workspace(db, workspace_id)
    invitation = db.scalar(select(WorkspaceInvitation).where(WorkspaceInvitation.id == invitation_id, WorkspaceInvitation.workspace_id == workspace_id))
    if invitation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found")
    if invitation.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "Invitation already answered")
    changed = db.execute(update(WorkspaceInvitation).where(WorkspaceInvitation.id == invitation_id, WorkspaceInvitation.status == "pending").values(status="cancelled", responded_at=func.now()))
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Invitation already answered")
    notify(db, invitation, invitation.invitee_id, "invitation.cancelled")
    record_event(db, invitation, user.id, "invitation.cancel")
    db.commit()
    db.refresh(invitation)
    invitee = db.get(User, invitation.invitee_id)
    return invitation_response(invitation, workspace, invitee)


@router.get("/inbox", response_model=InboxResponse)
def get_inbox(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> InboxResponse:
    invitation_rows = db.execute(
        select(WorkspaceInvitation, Workspace)
        .join(Workspace, Workspace.id == WorkspaceInvitation.workspace_id)
        .where(WorkspaceInvitation.invitee_id == user.id)
        .order_by(WorkspaceInvitation.id.desc()).limit(100)
    ).all()
    notification_rows = db.execute(
        select(Notification, Workspace)
        .join(Workspace, Workspace.id == Notification.workspace_id)
        .where(Notification.user_id == user.id)
        .order_by(Notification.id.desc()).limit(100)
    ).all()
    return InboxResponse(
        invitations=[invitation_response(item, space, user) for item, space in invitation_rows],
        notifications=[NotificationResponse(
            id=item.id, workspace_id=item.workspace_id, workspace_name=space.name,
            invitation_id=item.invitation_id, kind=item.kind, is_read=item.is_read,
            created_at=item.created_at,
        ) for item, space in notification_rows],
    )


@router.get("/inbox/unread-count")
def unread_count(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, int]:
    count = db.scalar(select(func.count(Notification.id)).where(Notification.user_id == user.id, Notification.is_read.is_(False)))
    return {"count": count or 0}


@router.post("/inbox/notifications/{notification_id}/read", response_model=NotificationResponse)
def mark_read(
    notification_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> NotificationResponse:
    row = db.execute(
        select(Notification, Workspace).join(Workspace, Workspace.id == Notification.workspace_id)
        .where(Notification.id == notification_id, Notification.user_id == user.id)
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    item, space = row
    item.is_read = True
    db.commit()
    return NotificationResponse(
        id=item.id, workspace_id=item.workspace_id, workspace_name=space.name,
        invitation_id=item.invitation_id, kind=item.kind, is_read=item.is_read, created_at=item.created_at,
    )


@router.post("/inbox/invitations/{invitation_id}/{decision}", response_model=InvitationResponse)
def answer_invitation(
    invitation_id: int,
    decision: Literal["accept", "decline"],
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> InvitationResponse:
    workspace_id = db.scalar(select(WorkspaceInvitation.workspace_id).where(
        WorkspaceInvitation.id == invitation_id, WorkspaceInvitation.invitee_id == user.id))
    if workspace_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found")
    lock_workspace(db, workspace_id)
    invitation = db.scalar(select(WorkspaceInvitation).where(
        WorkspaceInvitation.id == invitation_id, WorkspaceInvitation.invitee_id == user.id))
    if invitation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found")
    if invitation.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "Invitation already answered")
    member = None
    if decision == "accept":
        member = db.scalar(select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == invitation.workspace_id,
            WorkspaceMember.user_id == user.id))
        if member is not None and member.status == "active":
            raise HTTPException(status.HTTP_409_CONFLICT, "Already a member")
    new_status = "accepted" if decision == "accept" else "declined"
    changed = db.execute(update(WorkspaceInvitation).where(WorkspaceInvitation.id == invitation_id, WorkspaceInvitation.status == "pending").values(status=new_status, responded_at=func.now()))
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Invitation already answered")
    if decision == "accept":
        revoke_workspace_grants(db, invitation.workspace_id, user.id, user.id)
        if member is None:
            db.add(WorkspaceMember(workspace_id=invitation.workspace_id, user_id=user.id, status="active"))
        else:
            member.status = "active"
        db.add(AuditLog(
            workspace_id=invitation.workspace_id, actor_id=user.id, action="member.add",
            resource_type="user", resource_id=user.id,
        ))
    notify(db, invitation, invitation.inviter_id, f"invitation.{new_status}")
    record_event(db, invitation, user.id, f"invitation.{new_status}")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Membership changed while answering invitation") from None
    db.refresh(invitation)
    workspace = db.get(Workspace, invitation.workspace_id)
    return invitation_response(invitation, workspace, user)
