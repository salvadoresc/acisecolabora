from fastapi.testclient import TestClient
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.models import AuditLog, WorkspaceInvitation, WorkspaceMember
from test_auth_workspaces import auth, client, db_engine, register  # noqa: F401


def test_invitation_does_not_grant_access_until_accepted(client: TestClient, db_engine):
    manager = register(client, "invite-manager@example.com", "manager")
    invitee = register(client, "invitee@example.com")
    other = register(client, "other@example.com")
    m = auth(client, manager["email"])
    i = auth(client, invitee["email"])
    o = auth(client, other["email"])
    space = client.post("/workspaces", headers=m, json={"name": "Private"}).json()["id"]
    path = f"/workspaces/{space}/invitations"

    assert client.post(path, json={"email": invitee["email"]}).status_code == 401
    assert client.post(path, headers=o, json={"email": invitee["email"]}).status_code == 404
    assert client.post(path, headers=m, json={"email": "missing@example.com"}).status_code == 404
    assert client.post(path, headers=m, json={"email": manager["email"]}).status_code == 404
    assert client.post(path, headers=m, json={"email": invitee["email"], "role": "manager"}).status_code == 422
    created = client.post(path, headers=m, json={"email": invitee["email"]})
    assert created.status_code == 201
    invitation_id = created.json()["id"]
    assert created.json()["status"] == "pending"
    assert client.post(path, headers=m, json={"email": invitee["email"]}).status_code == 409
    assert client.get(f"/workspaces/{space}", headers=i).status_code == 404
    assert client.get(f"/workspaces/{space}/documents", headers=i).status_code == 404
    assert client.get(f"/workspaces/{space}/users/search?email=oth", headers=i).status_code == 404
    assert client.get(path, headers=i).status_code == 404
    assert client.get(f"/inbox/invitations/{invitation_id}/accept", headers=i).status_code == 405
    assert client.post(f"/inbox/invitations/{invitation_id}/accept", headers=o).status_code == 404
    assert client.get("/inbox", headers=o).json()["invitations"] == []
    with Session(db_engine) as db:
        assert db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == space, WorkspaceMember.user_id == invitee["id"])) is None

    assert client.get("/inbox/unread-count", headers=i).json() == {"count": 1}
    inbox = client.get("/inbox", headers=i).json()
    assert inbox["invitations"][0]["id"] == invitation_id
    assert inbox["notifications"][0]["kind"] == "invitation.received"
    assert client.post(f"/inbox/notifications/{inbox['notifications'][0]['id']}/read", headers=o).status_code == 404
    assert client.post(f"/inbox/notifications/{inbox['notifications'][0]['id']}/read", headers=i).status_code == 200
    assert client.get("/inbox/unread-count", headers=i).json() == {"count": 0}

    accepted = client.post(f"/inbox/invitations/{invitation_id}/accept", headers=i)
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "accepted"
    assert client.post(f"/inbox/invitations/{invitation_id}/accept", headers=i).status_code == 409
    assert client.post(f"/inbox/invitations/{invitation_id}/decline", headers=i).status_code == 409
    assert client.get(f"/workspaces/{space}", headers=i).status_code == 200
    assert client.get(f"/workspaces/{space}/documents", headers=i).status_code == 200
    assert client.get("/inbox/unread-count", headers=m).json() == {"count": 1}
    assert client.get("/inbox", headers=m).json()["notifications"][0]["kind"] == "invitation.accepted"
    with Session(db_engine) as db:
        membership = db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == space, WorkspaceMember.user_id == invitee["id"]))
        assert membership.status == "active"
        assert db.get(WorkspaceInvitation, invitation_id).status == "accepted"
        actions = db.scalars(select(AuditLog.action).where(AuditLog.workspace_id == space).order_by(AuditLog.id)).all()
        assert actions == ["workspace.create", "invitation.create", "member.add", "invitation.accepted"]


def test_decline_cancel_reinvite_and_old_membership_compatibility(client: TestClient, db_engine):
    manager = register(client, "flow-manager@example.com", "manager")
    invitee = register(client, "flow-invitee@example.com")
    other_manager = register(client, "flow-other-manager@example.com", "manager")
    m = auth(client, manager["email"])
    i = auth(client, invitee["email"])
    o = auth(client, other_manager["email"])
    space = client.post("/workspaces", headers=m, json={"name": "Flow"}).json()["id"]
    other_space = client.post("/workspaces", headers=o, json={"name": "Other"}).json()["id"]
    path = f"/workspaces/{space}/invitations"
    first = client.post(path, headers=m, json={"email": invitee["email"]}).json()["id"]
    assert client.post(f"/inbox/invitations/{first}/decline", headers=i).json()["status"] == "declined"
    assert client.post(f"/inbox/invitations/{first}/decline", headers=i).status_code == 409
    assert client.get(f"/workspaces/{space}", headers=i).status_code == 404
    assert client.get("/inbox", headers=m).json()["notifications"][0]["kind"] == "invitation.declined"

    second = client.post(path, headers=m, json={"email": invitee["email"]}).json()["id"]
    assert second != first
    assert client.post(f"/workspaces/{other_space}/invitations/{second}/cancel", headers=o).status_code == 404
    assert client.post(f"/workspaces/{space}/invitations/{second}/cancel", headers=o).status_code == 404
    assert client.post(f"/workspaces/{space}/invitations/{second}/cancel", headers=i).status_code == 404
    assert client.post(f"/workspaces/{space}/invitations/{second}/cancel", headers=m).json()["status"] == "cancelled"
    assert client.post(f"/workspaces/{space}/invitations/{second}/cancel", headers=m).status_code == 409
    assert client.post(f"/inbox/invitations/{second}/accept", headers=i).status_code == 409
    assert client.get("/inbox", headers=i).json()["notifications"][0]["kind"] == "invitation.cancelled"

    third = client.post(path, headers=m, json={"email": invitee["email"]}).json()["id"]
    assert client.post(f"/inbox/invitations/{third}/accept", headers=i).status_code == 200
    assert client.post(path, headers=m, json={"email": invitee["email"]}).status_code == 409
    assert client.post(f"/workspaces/{space}/invitations/{third}/cancel", headers=m).status_code == 409
    assert client.delete(f"/workspaces/{space}/users/{invitee['id']}", headers=m).status_code == 204
    assert client.get(f"/workspaces/{space}", headers=i).status_code == 404
    fourth = client.post(path, headers=m, json={"email": invitee["email"]}).json()["id"]
    assert client.post(f"/inbox/invitations/{fourth}/accept", headers=i).status_code == 200
    with Session(db_engine) as db:
        memberships = db.scalars(select(WorkspaceMember).where(WorkspaceMember.workspace_id == space, WorkspaceMember.user_id == invitee["id"])).all()
        assert len(memberships) == 1
        assert memberships[0].status == "active"
        assert [row.status for row in db.scalars(select(WorkspaceInvitation).where(WorkspaceInvitation.workspace_id == space).order_by(WorkspaceInvitation.id))] == ["declined", "cancelled", "accepted", "accepted"]


def test_inbox_migration_preserves_existing_members(tmp_path, monkeypatch):
    db_path = tmp_path / "existing.db"
    url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(Config("alembic.ini"), "20261101_03")
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id, email, password_hash, account_type) VALUES (1, 'owner@example.com', 'test', 'manager'), (2, 'member@example.com', 'test', 'collaborator')"))
        connection.execute(text("INSERT INTO workspaces (id, name, owner_id) VALUES (1, 'Existing', 1)"))
        connection.execute(text("INSERT INTO workspace_members (workspace_id, user_id, status) VALUES (1, 1, 'active'), (1, 2, 'inactive')"))
    command.upgrade(Config("alembic.ini"), "head")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT user_id, status FROM workspace_members ORDER BY user_id")).all() == [(1, "active"), (2, "inactive")]
        assert connection.scalar(text("SELECT count(*) FROM workspace_invitations")) == 0
        assert connection.scalar(text("SELECT count(*) FROM notifications")) == 0
    engine.dispose()
