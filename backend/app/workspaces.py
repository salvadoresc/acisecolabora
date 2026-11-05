from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.authorization import lock_workspace, require_workspace_access, revoke_workspace_grants
from app.database import get_db
from app.models import AuditLog, Notification, User, Workspace, WorkspaceInvitation, WorkspaceMember
from app.schemas import AuditResponse, MemberAdd, MemberCreate, MemberResponse, UserSuggestion, WorkspaceCreate, WorkspaceResponse
from app.security import hash_password

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def cancel_pending_invitations(db: Session, workspace_id: int, invitee_id: int, actor_id: int) -> None:
    pending = db.scalars(select(WorkspaceInvitation).where(
        WorkspaceInvitation.workspace_id == workspace_id,
        WorkspaceInvitation.invitee_id == invitee_id,
        WorkspaceInvitation.status == "pending",
    )).all()
    for invitation in pending:
        invitation.status = "cancelled"
        invitation.responded_at = datetime.now(timezone.utc)
        db.add(Notification(user_id=invitee_id, workspace_id=workspace_id, invitation_id=invitation.id,
                            kind="invitation.cancelled", is_read=False))
        db.add(AuditLog(workspace_id=workspace_id, actor_id=actor_id, action="invitation.cancel",
                        resource_type="invitation", resource_id=invitation.id))


def workspace_response(workspace: Workspace, user: User) -> WorkspaceResponse:
    return WorkspaceResponse(
        id=workspace.id,
        name=workspace.name,
        owner_id=workspace.owner_id,
        created_at=workspace.created_at,
        role="manager" if workspace.owner_id == user.id else "collaborator",
    )


@router.post("", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
def create_workspace(
    request: WorkspaceCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> WorkspaceResponse:
    workspace = Workspace(name=request.name.strip(), owner_id=user.id)
    if not workspace.name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Name is required")
    db.add(workspace)
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, status="active"))
    db.add(AuditLog(workspace_id=workspace.id, actor_id=user.id, action="workspace.create", resource_type="workspace", resource_id=workspace.id))
    db.commit()
    db.refresh(workspace)
    return workspace_response(workspace, user)


@router.get("", response_model=list[WorkspaceResponse])
def list_workspaces(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[WorkspaceResponse]:
    workspaces = db.scalars(
        select(Workspace)
        .outerjoin(
            WorkspaceMember,
            and_(WorkspaceMember.workspace_id == Workspace.id, WorkspaceMember.user_id == user.id),
        )
        .where(or_(Workspace.owner_id == user.id, WorkspaceMember.status == "active"))
        .distinct()
        .order_by(Workspace.id)
    ).all()
    return [workspace_response(workspace, user) for workspace in workspaces]


@router.get("/{workspace_id}", response_model=WorkspaceResponse)
def get_workspace(
    workspace_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> WorkspaceResponse:
    return workspace_response(require_workspace_access(db, user, workspace_id), user)


@router.get("/{workspace_id}/audit", response_model=list[AuditResponse])
def list_audit(
    workspace_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[AuditLog]:
    require_workspace_access(db, user, workspace_id, manager_only=True)
    return db.scalars(
        select(AuditLog).where(AuditLog.workspace_id == workspace_id).order_by(AuditLog.id)
    ).all()


@router.get("/{workspace_id}/users", response_model=list[MemberResponse])
def list_members(
    workspace_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[MemberResponse]:
    require_workspace_access(db, user, workspace_id, manager_only=True)
    rows = db.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(User.email)
    ).all()
    return [MemberResponse(user_id=member.user_id, email=account.email, account_type=account.account_type, status=member.status) for member, account in rows]


@router.post("/{workspace_id}/users", response_model=MemberResponse, status_code=status.HTTP_201_CREATED)
def add_member(
    workspace_id: int,
    request: MemberAdd,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MemberResponse:
    workspace = require_workspace_access(db, user, workspace_id, manager_only=True)
    lock_workspace(db, workspace_id)
    account = db.scalar(select(User).where(User.email == str(request.email).lower()))
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Registered user not found")
    if account.id == workspace.owner_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Workspace owner is already a member")
    member = db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == account.id))
    if member is not None and member.status == "active":
        raise HTTPException(status.HTTP_409_CONFLICT, "Already a member")
    revoke_workspace_grants(db, workspace_id, account.id, user.id)
    if member is None:
        member = WorkspaceMember(workspace_id=workspace_id, user_id=account.id, status="active")
        db.add(member)
    else:
        member.status = "active"
    cancel_pending_invitations(db, workspace_id, account.id, user.id)
    db.add(AuditLog(workspace_id=workspace_id, actor_id=user.id, action="member.add", resource_type="user", resource_id=account.id))
    db.commit()
    return MemberResponse(user_id=account.id, email=account.email, account_type=account.account_type, status="active")


@router.post("/{workspace_id}/users/create", response_model=MemberResponse, status_code=status.HTTP_201_CREATED)
def create_collaborator(
    workspace_id: int,
    request: MemberCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MemberResponse:
    require_workspace_access(db, user, workspace_id, manager_only=True)
    email = str(request.email).lower()
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    account = User(email=email, password_hash=hash_password(request.password), account_type="collaborator")
    db.add(account)
    try:
        db.flush()
        db.add(WorkspaceMember(workspace_id=workspace_id, user_id=account.id, status="active"))
        db.add(AuditLog(workspace_id=workspace_id, actor_id=user.id, action="member.add", resource_type="user", resource_id=account.id))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered") from None
    return MemberResponse(user_id=account.id, email=email, account_type="collaborator", status="active")


@router.get("/{workspace_id}/users/search", response_model=list[UserSuggestion])
def search_collaborators(
    workspace_id: int,
    email: Annotated[str, Query(min_length=3, max_length=320)],
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[UserSuggestion]:
    workspace = require_workspace_access(db, user, workspace_id, manager_only=True)
    prefix = email.strip().lower()
    if len(prefix) < 3:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Enter at least three characters")
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    accounts = db.scalars(
        select(User)
        .outerjoin(
            WorkspaceMember,
            and_(WorkspaceMember.user_id == User.id, WorkspaceMember.workspace_id == workspace_id),
        )
        .where(
            User.id != workspace.owner_id,
            User.email.ilike(f"{escaped}%", escape="\\"),
            or_(WorkspaceMember.id.is_(None), WorkspaceMember.status == "inactive"),
        )
        .order_by(User.email)
        .limit(10)
    ).all()
    return [UserSuggestion(id=account.id, email=account.email) for account in accounts]


@router.delete("/{workspace_id}/users/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(
    workspace_id: int,
    member_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    workspace = require_workspace_access(db, user, workspace_id, manager_only=True)
    lock_workspace(db, workspace_id)
    if workspace.owner_id == member_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cannot remove workspace owner")
    member = db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == member_id, WorkspaceMember.status == "active"))
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    member.status = "inactive"
    revoke_workspace_grants(db, workspace_id, member_id, user.id)
    cancel_pending_invitations(db, workspace_id, member_id, user.id)
    db.add(AuditLog(workspace_id=workspace_id, actor_id=user.id, action="member.remove", resource_type="user", resource_id=member_id))
    db.commit()
