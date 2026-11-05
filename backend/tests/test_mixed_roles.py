"""One identity may own workspaces and collaborate in unrelated workspaces."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import collaboration
from app.models import AuditLog, DocumentVersion, WorkspaceMember
from test_collaboration import enter, live_path, receive_event
from test_documents import account, add_member, client, db_engine, workspace  # noqa: F401


@pytest.fixture(autouse=True)
def clear_live_rooms():
    collaboration.hub.rooms.clear()
    collaboration.hub.loop = None
    yield
    collaboration.hub.rooms.clear()
    collaboration.hub.loop = None


def receive_after_draft(socket, event_type: str) -> dict:
    # An HTTP save clears the author's transient draft before announcing the revision.
    for _ in range(6):
        event = socket.receive_json()
        if event["type"] == event_type:
            return event
        assert event["type"] in {"presence", "draft_clear"}, event
    pytest.fail(f"No {event_type} event received")


def test_collaborator_can_own_workspace_without_losing_foreign_access(client: TestClient, db_engine):
    pedro_id, pedro = account(client, "pedro-mixed@example.com", "manager")
    pablo_id, pablo = account(client, "pablo-mixed@example.com", "collaborator")
    cantera = workspace(client, pedro, "Cantera")
    dino = client.post(f"/workspaces/{cantera}/documents", headers=pedro,
                       json={"title": "Dino", "content": "first"}).json()
    base = f"/workspaces/{cantera}/documents/{dino['id']}"
    invitation = client.post(f"/workspaces/{cantera}/invitations", headers=pedro,
                             json={"email": "pablo-mixed@example.com"})
    assert invitation.status_code == 201
    assert client.get(base, headers=pablo).status_code == 404
    assert client.post(f"/inbox/invitations/{invitation.json()['id']}/accept", headers=pablo).status_code == 200
    assert client.get(base, headers=pablo).status_code == 404  # Membership is not a document grant.
    assert client.put(f"{base}/permissions/{pablo_id}", headers=pedro, json={"role": "edit"}).status_code == 200
    assert client.get(base, headers=pablo).json()["role"] == "edit"
    assert client.post(f"/workspaces/{cantera}/documents", headers=pablo, json={"title": "Forbidden"}).status_code == 403
    assert client.get(f"/workspaces/{cantera}/audit", headers=pablo).status_code == 403

    pablo_space = client.post("/workspaces", headers=pablo, json={"name": "Casa de Pablo"})
    assert pablo_space.status_code == 201
    own = pablo_space.json()
    assert own["owner_id"] == pablo_id and own["role"] == "manager"
    roles = {item["id"]: item["role"] for item in client.get("/workspaces", headers=pablo).json()}
    assert roles == {cantera: "collaborator", own["id"]: "manager"}
    assert client.get(base, headers=pablo).json()["role"] == "edit"
    assert client.patch(base, headers=pablo, json={"expected_revision": 1, "content": "Pablo's edit"}).status_code == 200
    assert client.post(f"/workspaces/{own['id']}/documents", headers=pablo, json={"title": "Own"}).status_code == 201
    assert client.get(f"/workspaces/{own['id']}/users", headers=pablo).status_code == 200
    assert client.get(f"/workspaces/{own['id']}/audit", headers=pablo).status_code == 200
    assert client.get(f"/workspaces/{own['id']}", headers=pedro).status_code == 404
    assert client.get(f"/workspaces/{own['id']}/users", headers=pedro).status_code == 404
    assert client.delete(f"/workspaces/{cantera}/users/{pedro_id}", headers=pedro).status_code == 400
    with Session(db_engine) as db:
        assert db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == cantera,
                                                       WorkspaceMember.user_id == pablo_id)).status == "active"
        assert db.scalar(select(AuditLog).where(AuditLog.workspace_id == cantera,
                                                AuditLog.action == "document.edit",
                                                AuditLog.actor_id == pablo_id)) is not None


def test_manager_can_join_foreign_workspace_with_document_roles_and_live_access(client: TestClient, db_engine):
    alpha_id, alpha = account(client, "alpha-mixed@example.com", "manager")
    beta_id, beta = account(client, "beta-mixed@example.com", "manager")
    reader_id, _ = account(client, "reader-mixed@example.com")
    alpha_space = workspace(client, alpha, "Alpha")
    beta_space = workspace(client, beta, "Beta")
    add_member(client, alpha_space, alpha, "reader-mixed@example.com")
    doc = client.post(f"/workspaces/{alpha_space}/documents", headers=alpha,
                      json={"title": "Shared", "content": "original"}).json()
    base = f"/workspaces/{alpha_space}/documents/{doc['id']}"
    assert client.get(f"/workspaces/{alpha_space}/users/search?email=beta", headers=alpha).json() == [
        {"id": beta_id, "email": "beta-mixed@example.com"}]
    sent = client.post(f"/workspaces/{alpha_space}/invitations", headers=alpha,
                       json={"email": "beta-mixed@example.com"})
    assert sent.status_code == 201
    assert client.get(base, headers=beta).status_code == 404
    assert client.post(f"/inbox/invitations/{sent.json()['id']}/accept", headers=beta).status_code == 200
    assert client.get(f"{base}/permissions/search?email=beta", headers=alpha).json() == [
        {"id": beta_id, "email": "beta-mixed@example.com"}]
    assert client.put(f"{base}/permissions/{beta_id}", headers=alpha, json={"role": "read"}).status_code == 200
    assert client.get(base, headers=beta).json()["role"] == "read"
    assert client.patch(base, headers=beta, json={"expected_revision": 1, "content": "denied"}).status_code == 403
    assert client.get(f"/workspaces/{alpha_space}/users", headers=beta).status_code == 403
    assert client.get(f"/workspaces/{alpha_space}/audit", headers=beta).status_code == 403
    assert client.get(f"/workspaces/{beta_space}/users", headers=beta).status_code == 200
    assert client.get(f"/workspaces/{beta_space}", headers=alpha).status_code == 404
    assert client.put(f"{base}/permissions/{alpha_id}", headers=alpha, json={"role": "admin"}).status_code == 404

    path = live_path(alpha_space, doc["id"])
    with client.websocket_connect(path) as owner_socket, client.websocket_connect(path) as beta_socket:
        enter(owner_socket, alpha)
        enter(beta_socket, beta)
        beta_socket.send_json({"type": "draft", "base_revision": 1, "sequence": 1,
                               "title": "Shared", "content": "read cannot publish"})
        assert receive_event(beta_socket, "error")["code"] == "forbidden"
        assert client.put(f"{base}/permissions/{beta_id}", headers=alpha, json={"role": "edit"}).status_code == 200
        beta_socket.send_json({"type": "draft", "base_revision": 1, "sequence": 2,
                               "title": "Shared", "content": "live from manager member"})
        assert receive_event(beta_socket, "draft_ack")["sequence"] == 2
        assert receive_event(owner_socket, "draft")["content"] == "live from manager member"
        saved = client.patch(base, headers=beta, json={"expected_revision": 1, "content": "saved by manager member"})
        assert saved.status_code == 200 and saved.json()["revision"] == 2
        assert receive_after_draft(owner_socket, "changed")["document"]["content"] == "saved by manager member"
        assert receive_event(beta_socket, "changed")["document"]["revision"] == 2
        assert client.put(f"{base}/permissions/{beta_id}", headers=alpha, json={"role": "admin"}).status_code == 200
        assert client.put(f"{base}/permissions/{reader_id}", headers=beta, json={"role": "read"}).status_code == 200
        assert client.post(f"/workspaces/{alpha_space}/invitations", headers=beta,
                           json={"email": "reader-mixed@example.com"}).status_code == 403
        assert client.delete(f"/workspaces/{alpha_space}/users/{reader_id}", headers=beta).status_code == 403
        assert client.delete(f"/workspaces/{alpha_space}/users/{beta_id}", headers=alpha).status_code == 204
        beta_socket.send_json({"type": "draft", "base_revision": 2, "sequence": 3,
                               "title": "Shared", "content": "revoked"})
        assert receive_event(beta_socket, "access_lost")["type"] == "access_lost"

    assert client.get(base, headers=beta).status_code == 404
    assert client.get(f"/workspaces/{beta_space}", headers=beta).status_code == 200
    with Session(db_engine) as db:
        versions = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == doc["id"])
                              .order_by(DocumentVersion.version_number)).all()
        assert [item.version_number for item in versions] == [1, 2]
        edits = db.scalars(select(AuditLog).where(AuditLog.workspace_id == alpha_space,
                                                 AuditLog.action == "document.edit",
                                                 AuditLog.actor_id == beta_id)).all()
        assert len(edits) == 1


def test_direct_add_accepts_manager_without_cross_workspace_authority(client: TestClient):
    owner_id, owner = account(client, "direct-owner@example.com", "collaborator")
    guest_id, guest = account(client, "direct-manager@example.com", "manager")
    space = workspace(client, owner, "Owned by original collaborator")
    assert client.post(f"/workspaces/{space}/users", headers=owner,
                       json={"email": "direct-manager@example.com"}).status_code == 201
    assert client.get(f"/workspaces/{space}", headers=guest).json()["role"] == "collaborator"
    assert client.get(f"/workspaces/{space}/users", headers=guest).status_code == 403
    assert client.delete(f"/workspaces/{space}/users/{owner_id}", headers=owner).status_code == 400
    assert client.post(f"/workspaces/{space}/invitations", headers=owner,
                       json={"email": "direct-owner@example.com"}).status_code == 409
    assert client.delete(f"/workspaces/{space}/users/{guest_id}", headers=owner).status_code == 204
    assert client.get(f"/workspaces/{space}", headers=guest).status_code == 404


def test_legacy_owner_without_membership_keeps_authority(client: TestClient, db_engine):
    owner_id, owner = account(client, "legacy-owner-mixed@example.com", "collaborator")
    space = workspace(client, owner, "Legacy owner")
    doc = client.post(f"/workspaces/{space}/documents", headers=owner,
                      json={"title": "Legacy document"}).json()
    with Session(db_engine) as db:
        membership = db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == space,
                                                          WorkspaceMember.user_id == owner_id))
        db.delete(membership)
        db.commit()

    assert client.get(f"/workspaces/{space}", headers=owner).json()["role"] == "manager"
    assert [item["id"] for item in client.get("/workspaces", headers=owner).json()] == [space]
    assert client.get(f"/workspaces/{space}/users", headers=owner).status_code == 200
    assert client.get(f"/workspaces/{space}/audit", headers=owner).status_code == 200
    assert client.get(f"/workspaces/{space}/documents/{doc['id']}", headers=owner).json()["role"] == "admin"
    assert client.post(f"/workspaces/{space}/users", headers=owner,
                       json={"email": "legacy-owner-mixed@example.com"}).status_code == 409
    assert client.post(f"/workspaces/{space}/invitations", headers=owner,
                       json={"email": "legacy-owner-mixed@example.com"}).status_code == 409
    assert client.put(f"/workspaces/{space}/documents/{doc['id']}/permissions/{owner_id}", headers=owner,
                      json={"role": "admin"}).status_code == 404
