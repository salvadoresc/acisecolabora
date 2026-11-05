"""Revocation must survive re-entry and invalidate stale invitations."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, DocumentPermission, DocumentVersion, WorkspaceInvitation, WorkspaceMember
from test_collaboration import enter, live_path, receive_event
from test_documents import account, client, db_engine, workspace  # noqa: F401


def test_reentry_requires_new_document_grant_and_preserves_other_workspace(client: TestClient, db_engine):
    _, owner = account(client, "revoke-owner@example.com", "collaborator")
    member_id, member = account(client, "revoke-member@example.com", "manager")
    first_space = workspace(client, owner, "First")
    other_space = workspace(client, member, "Member's own space")
    own_document = client.post(f"/workspaces/{other_space}/documents", headers=member,
                               json={"title": "Own"}).json()["id"]
    document = client.post(f"/workspaces/{first_space}/documents", headers=owner,
                           json={"title": "Shared", "content": "original"}).json()["id"]
    path = f"/workspaces/{first_space}/documents/{document}"
    assert client.post(f"/workspaces/{first_space}/users", headers=owner,
                       json={"email": "revoke-member@example.com"}).status_code == 201
    assert client.put(f"{path}/permissions/{member_id}", headers=owner,
                      json={"role": "edit"}).status_code == 200
    assert client.get(path, headers=member).json()["role"] == "edit"

    with client.websocket_connect(live_path(first_space, document)) as socket:
        enter(socket, member)
        assert client.delete(f"/workspaces/{first_space}/users/{member_id}", headers=owner).status_code == 204
        socket.send_json({"type": "draft", "base_revision": 1, "sequence": 1,
                          "title": "Shared", "content": "after removal"})
        assert receive_event(socket, "access_lost")["type"] == "access_lost"

    assert client.get(path, headers=member).status_code == 404
    assert client.get(f"/workspaces/{other_space}/documents/{own_document}", headers=member).status_code == 200
    # Simulate a residual grant left by a removal before this fix was deployed.
    with Session(db_engine) as db:
        db.add(DocumentPermission(document_id=document, user_id=member_id, role="edit"))
        db.commit()
    invitation = client.post(f"/workspaces/{first_space}/invitations", headers=owner,
                             json={"email": "revoke-member@example.com"})
    assert invitation.status_code == 201
    assert client.post(f"/inbox/invitations/{invitation.json()['id']}/accept", headers=member).status_code == 200
    assert client.get(f"/workspaces/{first_space}", headers=member).status_code == 200
    assert client.get(path, headers=member).status_code == 404
    assert client.patch(path, headers=member, json={"expected_revision": 1, "content": "forbidden"}).status_code == 404

    with Session(db_engine) as db:
        assert db.scalar(select(DocumentPermission).where(DocumentPermission.document_id == document,
                                                          DocumentPermission.user_id == member_id)) is None
        versions = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == document)).all()
        assert len(versions) == 1 and versions[0].content == "original"
        actions = db.scalars(select(AuditLog.action).where(AuditLog.workspace_id == first_space)
                             .order_by(AuditLog.id)).all()
        assert actions.count("permission.revoke") == 2  # removal and legacy cleanup on re-entry
        assert actions.index("permission.revoke") < actions.index("member.remove")

    assert client.put(f"{path}/permissions/{member_id}", headers=owner,
                      json={"role": "edit"}).status_code == 200
    assert client.get(path, headers=member).json()["role"] == "edit"


def test_direct_reactivation_clears_legacy_document_grants(client: TestClient, db_engine):
    _, owner = account(client, "legacy-owner@example.com", "manager")
    member_id, member = account(client, "legacy-member@example.com", "collaborator")
    space = workspace(client, owner, "Legacy")
    document = client.post(f"/workspaces/{space}/documents", headers=owner,
                           json={"title": "Legacy"}).json()["id"]
    path = f"/workspaces/{space}/documents/{document}"
    assert client.post(f"/workspaces/{space}/users", headers=owner,
                       json={"email": "legacy-member@example.com"}).status_code == 201
    assert client.delete(f"/workspaces/{space}/users/{member_id}", headers=owner).status_code == 204
    with Session(db_engine) as db:
        db.add(DocumentPermission(document_id=document, user_id=member_id, role="read"))
        db.commit()
    assert client.post(f"/workspaces/{space}/users", headers=owner,
                       json={"email": "legacy-member@example.com"}).status_code == 201
    assert client.get(path, headers=member).status_code == 404


def test_direct_add_and_removal_invalidate_old_pending_invitation(client: TestClient, db_engine):
    owner_id, owner = account(client, "pending-owner@example.com", "collaborator")
    member_id, member = account(client, "pending-member@example.com", "manager")
    space = workspace(client, owner, "Pending")
    invitations = f"/workspaces/{space}/invitations"
    first = client.post(invitations, headers=owner, json={"email": "pending-member@example.com"}).json()["id"]
    assert client.post(f"/workspaces/{space}/users", headers=owner,
                       json={"email": "pending-member@example.com"}).status_code == 201
    assert client.post(f"/inbox/invitations/{first}/accept", headers=member).status_code == 409
    assert client.get(f"/workspaces/{space}", headers=member).status_code == 200
    assert client.delete(f"/workspaces/{space}/users/{owner_id}", headers=owner).status_code == 400

    # A pending invitation can also coexist with an active member in legacy data.
    with Session(db_engine) as db:
        db.add(WorkspaceInvitation(workspace_id=space, inviter_id=owner_id,
                                   invitee_id=member_id, status="pending"))
        db.commit()
    stale = client.get(invitations, headers=owner).json()[0]["id"]
    assert client.delete(f"/workspaces/{space}/users/{member_id}", headers=owner).status_code == 204
    assert client.post(f"/inbox/invitations/{stale}/accept", headers=member).status_code == 409
    assert client.get(f"/workspaces/{space}", headers=member).status_code == 404
    with Session(db_engine) as db:
        membership = db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == space,
                                                            WorkspaceMember.user_id == member_id))
        assert membership.status == "inactive"
        assert db.get(WorkspaceInvitation, first).status == "cancelled"
        assert db.get(WorkspaceInvitation, stale).status == "cancelled"
        actions = db.scalars(select(AuditLog.action).where(AuditLog.workspace_id == space)).all()
        assert actions.count("invitation.cancel") == 2

    fresh = client.post(invitations, headers=owner, json={"email": "pending-member@example.com"})
    assert fresh.status_code == 201
    assert client.post(f"/inbox/invitations/{fresh.json()['id']}/accept", headers=member).status_code == 200
    assert client.get(f"/workspaces/{space}", headers=member).status_code == 200
