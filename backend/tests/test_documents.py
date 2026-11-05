import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ.setdefault("JWT_SECRET", "test-only-jwt-secret-never-deploy")

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import AuditLog, Document, DocumentVersion, User, Workspace
from app.security import hash_password


@pytest.fixture
def db_engine():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def client(db_engine):
    def test_db():
        with Session(db_engine) as session:
            yield session

    app.dependency_overrides[get_db] = test_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def account(client: TestClient, email: str, kind: str = "collaborator") -> tuple[int, dict[str, str]]:
    response = client.post("/auth/register", json={"email": email, "password": "a-long-test-password", "account_type": kind})
    assert response.status_code == 201
    login = client.post("/auth/login", json={"email": email, "password": "a-long-test-password"})
    assert login.status_code == 200
    return response.json()["id"], {"Authorization": f"Bearer {login.json()['access_token']}"}


def workspace(client: TestClient, headers: dict[str, str], name: str) -> int:
    response = client.post("/workspaces", headers=headers, json={"name": name})
    assert response.status_code == 201
    return response.json()["id"]


def add_member(client: TestClient, workspace_id: int, manager: dict[str, str], email: str) -> None:
    assert client.post(f"/workspaces/{workspace_id}/users", headers=manager, json={"email": email}).status_code == 201


def test_direct_document_access_does_not_reveal_other_documents(client: TestClient):
    reader_id, reader = account(client, "direct-reader@example.com")
    _, manager = account(client, "direct-manager@example.com", "manager")
    space = workspace(client, manager, "Direct access")
    add_member(client, space, manager, "direct-reader@example.com")
    allowed = client.post(f"/workspaces/{space}/documents", headers=manager, json={"title": "Allowed"}).json()["id"]
    private = client.post(f"/workspaces/{space}/documents", headers=manager, json={"title": "Private"}).json()["id"]
    assert client.put(f"/workspaces/{space}/documents/{allowed}/permissions/{reader_id}", headers=manager, json={"role": "read"}).status_code == 200

    allowed_path = f"/workspaces/{space}/documents/{allowed}"
    private_path = f"/workspaces/{space}/documents/{private}"
    assert client.get(allowed_path, headers=reader).status_code == 200
    denied = client.get(private_path, headers=reader)
    missing = client.get(f"/workspaces/{space}/documents/999999", headers=reader)
    assert denied.status_code == missing.status_code == 404
    assert denied.json() == missing.json() == {"detail": "Document not found"}
    assert client.get(private_path, headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert client.patch(allowed_path, headers=reader, json={"expected_revision": 1, "content": "Denied"}).status_code == 403
    assert client.patch(private_path, headers=reader, json={"expected_revision": 1, "content": "Denied"}).status_code == 404
    version_id = client.get(f"{private_path}/versions", headers=manager).json()[0]["id"]
    assert client.post(f"{private_path}/restore/{version_id}", headers=reader, json={"expected_revision": 1}).status_code == 404
    assert client.get(allowed_path, headers=reader).status_code == 200


def test_document_role_matrix_and_isolation(client: TestClient, db_engine):
    _, manager_a = account(client, "owner-a@example.com", "manager")
    _, manager_b = account(client, "owner-b@example.com", "manager")
    reader_id, reader = account(client, "reader@example.com")
    editor_id, editor = account(client, "editor@example.com")
    admin_id, admin = account(client, "admin@example.com")
    outsider_id, outsider = account(client, "outsider@example.com")
    space_a = workspace(client, manager_a, "A")
    space_b = workspace(client, manager_b, "B")
    for email in ("reader@example.com", "editor@example.com", "admin@example.com"):
        add_member(client, space_a, manager_a, email)
    add_member(client, space_b, manager_b, "outsider@example.com")

    assert client.get(f"/workspaces/{space_a}/documents").status_code == 401
    assert client.post(f"/workspaces/{space_a}/documents", headers=reader, json={"title": "No"}).status_code == 403
    created = client.post(f"/workspaces/{space_a}/documents", headers=manager_a, json={"title": "Notes", "content": "first"})
    assert created.status_code == 201
    doc = created.json()
    assert doc["workspace_id"] == space_a and doc["role"] == "admin" and doc["revision"] == 1
    other_doc = client.post(f"/workspaces/{space_b}/documents", headers=manager_b, json={"title": "Private"}).json()["id"]
    base = f"/workspaces/{space_a}/documents/{doc['id']}"

    assert client.get(f"/workspaces/{space_a}/documents", headers=manager_b).status_code == 404
    assert client.get(base, headers=manager_b).status_code == 404
    assert client.get(f"/workspaces/{space_b}/documents/{doc['id']}", headers=manager_b).status_code == 404
    assert client.get(f"/workspaces/{space_a}/documents/{other_doc}", headers=manager_a).status_code == 404
    assert client.get(base, headers=outsider).status_code == 404
    assert client.get(base, headers=reader).status_code == 404
    assert client.get(f"/workspaces/{space_a}/documents", headers=reader).json() == []
    assert client.put(f"{base}/permissions/{outsider_id}", headers=manager_a, json={"role": "read"}).status_code == 404

    assert client.put(f"{base}/permissions/{reader_id}", headers=manager_a, json={"role": "read"}).status_code == 200
    assert client.get(base, headers=reader).json()["role"] == "read"
    assert [item["id"] for item in client.get(f"/workspaces/{space_a}/documents", headers=reader).json()] == [doc["id"]]
    assert client.patch(base, headers=reader, json={"content": "bad", "expected_revision": 1}).status_code == 403
    assert client.put(f"{base}/permissions/{editor_id}", headers=reader, json={"role": "edit"}).status_code == 403
    assert client.delete(base, headers=reader).status_code == 403

    assert client.put(f"{base}/permissions/{editor_id}", headers=manager_a, json={"role": "edit"}).status_code == 200
    updated = client.patch(base, headers=editor, json={"content": "second", "expected_revision": 1})
    assert updated.status_code == 200
    assert updated.json()["revision"] == 2 and updated.json()["content"] == "second"
    assert client.get(f"{base}/permissions", headers=editor).status_code == 403
    assert client.put(f"{base}/permissions/{reader_id}", headers=editor, json={"role": "admin"}).status_code == 403
    assert client.delete(base, headers=editor).status_code == 403

    assert client.put(f"{base}/permissions/{admin_id}", headers=manager_a, json={"role": "admin"}).status_code == 200
    assert client.get(f"{base}/permissions", headers=admin).status_code == 200
    assert client.put(f"{base}/permissions/{reader_id}", headers=admin, json={"role": "edit"}).status_code == 200
    assert client.get(base, headers=reader).json()["role"] == "edit"
    assert client.delete(f"{base}/permissions/{reader_id}", headers=admin).status_code == 204
    assert client.get(base, headers=reader).status_code == 404
    assert client.delete(base, headers=admin).status_code == 204
    assert client.get(base, headers=manager_a).status_code == 404
    assert client.get(f"/workspaces/{space_a}/documents", headers=manager_a).json() == []
    with Session(db_engine) as db:
        actions = db.scalars(
            select(AuditLog.action)
            .where(AuditLog.workspace_id == space_a, AuditLog.resource_type.in_(["document", "document_permission"]))
            .order_by(AuditLog.id)
        ).all()
    assert actions == [
        "document.create", "permission.grant", "permission.grant", "document.edit",
        "permission.grant", "permission.update", "permission.revoke", "document.delete",
    ]


def test_revocation_validation_conflict_and_audit(client: TestClient, db_engine):
    manager_id, manager = account(client, "owner@example.com", "manager")
    reader_id, reader = account(client, "member@example.com")
    space = workspace(client, manager, "Project")
    add_member(client, space, manager, "member@example.com")
    collection = f"/workspaces/{space}/documents"
    assert client.post(collection, headers=manager, json={"title": "  "}).status_code == 422
    assert client.post(collection, headers=manager, json={"title": "X", "workspace_id": space}).status_code == 422
    assert client.get(f"{collection}/999999", headers=manager).status_code == 404
    created = client.post(collection, headers=manager, json={"title": " Draft ", "content": "one"}).json()
    base = f"{collection}/{created['id']}"
    assert created["title"] == "Draft"
    assert client.patch(base, headers=manager, json={"expected_revision": 1}).status_code == 422
    assert client.patch(base, headers=manager, json={"expected_revision": 1, "workspace_id": 999, "content": "bad"}).status_code == 422
    assert client.patch(base, headers=manager, json={"expected_revision": 1, "created_by": reader_id, "content": "bad"}).status_code == 422
    assert client.put(f"{base}/permissions/{reader_id}", headers=manager, json={"role": "owner"}).status_code == 422
    assert client.put(f"{base}/permissions/{reader_id}", headers=manager, json={"role": "read", "workspace_id": 999}).status_code == 422
    assert client.put(f"{base}/permissions/{reader_id}", headers=manager, json={"role": "read"}).status_code == 200
    assert client.patch(base, headers=manager, json={"expected_revision": 1, "content": "two"}).status_code == 200
    assert client.patch(base, headers=manager, json={"expected_revision": 1, "content": "stale"}).status_code == 409
    assert client.get(base, headers=manager).json()["content"] == "two"
    assert client.delete(f"/workspaces/{space}/users/{reader_id}", headers=manager).status_code == 204
    assert client.get(collection, headers=reader).status_code == 404
    assert client.get(base, headers=reader).status_code == 404
    assert client.patch(base, headers=reader, json={"expected_revision": 2, "content": "bad"}).status_code == 404
    assert client.put(f"{base}/permissions/{reader_id}", headers=manager, json={"role": "edit"}).status_code == 404
    with Session(db_engine) as db:
        document = db.get(Document, created["id"])
        actions = db.scalars(select(AuditLog.action).where(AuditLog.workspace_id == space).order_by(AuditLog.id)).all()
    assert document.workspace_id == space and document.created_by == manager_id and document.revision == 2
    assert actions == ["workspace.create", "member.add", "document.create", "permission.grant", "document.edit", "permission.revoke", "member.remove"]


def test_document_migration_preserves_existing_rows(tmp_path, monkeypatch):
    db_path = tmp_path / "migration.db"
    url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config("alembic.ini")
    command.upgrade(config, "20261101_01")
    engine = create_engine(url)
    with Session(engine) as db:
        db.add(User(id=42, email="existing@example.com", password_hash="hash", account_type="manager"))
        db.add(Workspace(id=81, name="Existing", owner_id=42))
        db.commit()
    command.upgrade(config, "head")
    with Session(engine) as db:
        assert db.get(User, 42).email == "existing@example.com"
        assert db.get(Workspace, 81).name == "Existing"
    assert {"documents", "document_permissions"}.issubset(inspect(engine).get_table_names())
    engine.dispose()


def test_versions_diff_restore_and_audit(client: TestClient, db_engine):
    manager_id, manager = account(client, "history-owner@example.com", "manager")
    editor_id, editor = account(client, "history-editor@example.com")
    reader_id, reader = account(client, "history-reader@example.com")
    _, outsider = account(client, "history-outsider@example.com", "manager")
    space = workspace(client, manager, "History")
    other_space = workspace(client, outsider, "Other")
    add_member(client, space, manager, "history-editor@example.com")
    add_member(client, space, manager, "history-reader@example.com")
    created = client.post(f"/workspaces/{space}/documents", headers=manager, json={"title": "Notes", "content": "first\n"})
    assert created.status_code == 201
    document_id = created.json()["id"]
    base = f"/workspaces/{space}/documents/{document_id}"
    first = client.get(f"{base}/versions", headers=manager).json()
    assert len(first) == 1 and first[0]["version_number"] == 1 and first[0]["author_id"] == manager_id
    assert first[0]["author_label"] == "history-owner@example.com"
    assert first[0]["source_version_id"] is None
    first_detail = client.get(f"{base}/versions/{first[0]['id']}", headers=manager).json()
    assert first_detail["content"] == "first\n" and first_detail["author_label"] == "history-owner@example.com"

    assert client.put(f"{base}/permissions/{editor_id}", headers=manager, json={"role": "edit"}).status_code == 200
    assert client.put(f"{base}/permissions/{reader_id}", headers=manager, json={"role": "read"}).status_code == 200
    edited = client.patch(base, headers=editor, json={"expected_revision": 1, "content": "second\n"})
    assert edited.status_code == 200 and edited.json()["revision"] == 2
    reader_history = client.get(f"{base}/versions", headers=reader).json()
    assert [v["version_number"] for v in reader_history] == [1, 2]
    assert [v["author_label"] for v in reader_history] == ["history-owner@example.com", "history-editor@example.com"]
    assert client.patch(base, headers=editor, json={"expected_revision": 1, "content": "stale"}).status_code == 409
    assert len(client.get(f"{base}/versions", headers=manager).json()) == 2
    changed_title = client.patch(base, headers=manager, json={"expected_revision": 2, "title": "New title"})
    assert changed_title.status_code == 200 and changed_title.json()["revision"] == 3
    assert len(client.get(f"{base}/versions", headers=manager).json()) == 3
    comparison = client.get(f"{base}/diff?from=1&to=2", headers=reader)
    assert comparison.status_code == 200
    assert "-first" in comparison.json()["diff"] and "+second" in comparison.json()["diff"]
    assert client.get(f"{base}/diff?from=1&to=99", headers=reader).status_code == 404
    assert client.get(f"{base}/versions/999999", headers=reader).status_code == 404
    assert client.post(f"{base}/restore/{first[0]['id']}", headers=reader, json={"expected_revision": 3}).status_code == 403

    restored = client.post(f"{base}/restore/{first[0]['id']}", headers=editor, json={"expected_revision": 3})
    assert restored.status_code == 200 and restored.json()["content"] == "first\n" and restored.json()["revision"] == 4
    versions = client.get(f"{base}/versions", headers=manager).json()
    assert [v["version_number"] for v in versions] == [1, 2, 3, 4]
    assert versions[-1]["source_version_id"] == first[0]["id"] and versions[-1]["author_id"] == editor_id
    assert client.post(f"{base}/restore/{first[0]['id']}", headers=editor, json={"expected_revision": 3}).status_code == 409
    assert len(client.get(f"{base}/versions", headers=manager).json()) == 4
    assert client.get(f"{base}/versions/{first[0]['id']}", headers=manager).json()["content"] == "first\n"
    with Session(db_engine) as db:
        stored = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == document_id).order_by(DocumentVersion.version_number)).all()
        assert [version.content for version in stored] == ["first\n", "second\n", "second\n", "first\n"]

    other = client.post(f"/workspaces/{other_space}/documents", headers=outsider, json={"title": "Private"}).json()
    other_version_id = client.get(f"/workspaces/{other_space}/documents/{other['id']}/versions", headers=outsider).json()[0]["id"]
    assert client.get(f"{base}/versions/{other_version_id}", headers=manager).status_code == 404
    assert client.post(f"{base}/restore/{other_version_id}", headers=manager, json={"expected_revision": 4}).status_code == 404
    assert client.get(f"{base}/versions", headers=outsider).status_code == 404
    assert client.get(f"{base}/diff?from=1&to=2", headers=outsider).status_code == 404
    assert client.post(f"{base}/restore/{first[0]['id']}", headers=outsider, json={"expected_revision": 4}).status_code == 404
    assert client.get(f"/workspaces/{space}/audit", headers=reader).status_code == 403
    assert client.get(f"/workspaces/{space}/audit", headers=outsider).status_code == 404
    audit = client.get(f"/workspaces/{space}/audit", headers=manager)
    assert audit.status_code == 200
    document_actions = [row for row in audit.json() if row["resource_type"] == "document"]
    assert [row["action"] for row in document_actions] == ["document.create", "document.edit", "document.edit", "document.restore"]
    assert all(row["actor_id"] and row["resource_id"] == document_id and row["created_at"] for row in document_actions)

    assert client.delete(f"/workspaces/{space}/users/{reader_id}", headers=manager).status_code == 204
    assert client.get(f"{base}/versions", headers=reader).status_code == 404
    assert client.post(f"{base}/restore/{first[0]['id']}", headers=reader, json={"expected_revision": 4}).status_code == 404


def test_migration_backfills_current_content_without_rewriting_document(tmp_path, monkeypatch):
    db_path = tmp_path / "existing.db"
    url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config("alembic.ini")
    command.upgrade(config, "20261101_02")
    engine = create_engine(url, connect_args={"check_same_thread": False})
    with Session(engine) as db:
        db.add(User(id=42, email="backfill-owner@example.com", password_hash=hash_password("a-long-test-password"), account_type="manager"))
        db.add(User(id=43, email="backfill-editor@example.com", password_hash="hash", account_type="collaborator"))
        db.commit()
        db.add(Workspace(id=81, name="Existing", owner_id=42))
        db.commit()
        db.add(Document(id=99, workspace_id=81, title="Old", current_content="current", created_by=42, revision=5))
        db.commit()
        db.add(AuditLog(workspace_id=81, actor_id=43, action="document.edit", resource_type="document", resource_id=99))
        db.commit()
    command.upgrade(config, "head")
    with Session(engine) as db:
        document = db.get(Document, 99)
        versions = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == 99)).all()
        assert document.current_content == "current" and document.revision == 5
        assert len(versions) == 1 and versions[0].version_number == 1
        assert versions[0].content == "current" and versions[0].author_id == 43

    def test_db():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = test_db
    with TestClient(app) as test_client:
        login = test_client.post("/auth/login", json={"email": "backfill-owner@example.com", "password": "a-long-test-password"})
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        edited = test_client.patch("/workspaces/81/documents/99", headers=headers, json={"expected_revision": 5, "content": "next"})
        assert edited.status_code == 200 and edited.json()["revision"] == 6
        assert [item["version_number"] for item in test_client.get("/workspaces/81/documents/99/versions", headers=headers).json()] == [1, 2]
    app.dependency_overrides.clear()
    engine.dispose()


def test_share_by_email_requires_document_admin_and_active_target(client: TestClient):
    _, owner = account(client, "share-owner@example.com", "manager")
    reader_id, reader = account(client, "share-reader@example.com")
    admin_id, admin = account(client, "share-admin@example.com")
    _, outsider = account(client, "share-outsider@example.com", "manager")
    account(client, "foreign-member@example.com")
    space = workspace(client, owner, "Shared")
    other_space = workspace(client, outsider, "Other")
    add_member(client, other_space, outsider, "foreign-member@example.com")
    for email in ("share-reader@example.com", "share-admin@example.com"):
        add_member(client, space, owner, email)
    doc_id = client.post(f"/workspaces/{space}/documents", headers=owner, json={"title": "Plan"}).json()["id"]
    path = f"/workspaces/{space}/documents/{doc_id}/permissions/by-email"
    assert client.put(path, headers=reader, json={"email": "share-admin@example.com", "role": "admin"}).status_code == 404
    assert client.put(path, headers=owner, json={"email": "foreign-member@example.com", "role": "read"}).status_code == 404
    assert client.put(path, headers=owner, json={"email": "share-reader@example.com", "role": "owner"}).status_code == 422
    assert client.put(path, headers=owner, json={"email": "share-reader@example.com", "role": "read", "workspace_id": other_space}).status_code == 422
    assert client.put(path, headers=owner, json={"email": "share-admin@example.com", "role": "admin"}).status_code == 200
    assert client.put(path, headers=admin, json={"email": "share-reader@example.com", "role": "read"}).status_code == 200
    assert client.put(path, headers=reader, json={"email": "share-admin@example.com", "role": "edit"}).status_code == 403
    changed = client.put(f"/workspaces/{space}/documents/{doc_id}/permissions/{reader_id}", headers=admin, json={"role": "edit"})
    assert changed.status_code == 200 and changed.json()["role"] == "edit"
    assert client.get(f"/workspaces/{space}/documents/{doc_id}", headers=reader).json()["role"] == "edit"
    assert client.put(f"/workspaces/{space}/documents/{doc_id}/permissions/{admin_id}", headers=reader, json={"role": "read"}).status_code == 403
    assert client.put(f"/workspaces/{space}/documents/{doc_id}/permissions/{reader_id}", headers=admin, json={"role": "admin"}).json()["role"] == "admin"
    assert client.get(f"/workspaces/{space}/documents/{doc_id}", headers=reader).json()["role"] == "admin"
    assert client.put(f"/workspaces/{other_space}/documents/{doc_id}/permissions/by-email", headers=outsider, json={"email": "share-reader@example.com", "role": "admin"}).status_code == 404
    assert client.delete(f"/workspaces/{space}/users/{reader_id}", headers=owner).status_code == 204
    assert client.put(path, headers=admin, json={"email": "share-reader@example.com", "role": "read"}).status_code == 404
    assert client.get(f"/workspaces/{space}/documents/{doc_id}", headers=reader).status_code == 404


def test_document_permission_search_only_returns_active_eligible_members(client: TestClient):
    _, owner = account(client, "eligible-owner@example.com", "manager")
    _, other_owner = account(client, "eligible-other-owner@example.com", "manager")
    _, admin = account(client, "document-admin@example.com")
    _, viewer = account(client, "document-viewer@example.com")
    candidate_id, candidate = account(client, "eligible-candidate@example.com")
    account(client, "eligible-granted@example.com")
    inactive_id, _ = account(client, "eligible-inactive@example.com")
    account(client, "eligible-outside@example.com")
    account(client, "eligible-pending@example.com")
    space = workspace(client, owner, "Search permissions")
    other_space = workspace(client, other_owner, "Other search")
    for email in ("document-admin@example.com", "document-viewer@example.com", "eligible-candidate@example.com", "eligible-granted@example.com", "eligible-inactive@example.com"):
        add_member(client, space, owner, email)
    add_member(client, other_space, other_owner, "eligible-outside@example.com")
    assert client.delete(f"/workspaces/{space}/users/{inactive_id}", headers=owner).status_code == 204
    assert client.post(f"/workspaces/{space}/invitations", headers=owner, json={"email": "eligible-pending@example.com"}).status_code == 201
    document_id = client.post(f"/workspaces/{space}/documents", headers=owner, json={"title": "Search"}).json()["id"]
    base = f"/workspaces/{space}/documents/{document_id}/permissions"
    assert client.put(f"{base}/by-email", headers=owner, json={"email": "document-admin@example.com", "role": "admin"}).status_code == 200
    assert client.put(f"{base}/by-email", headers=owner, json={"email": "document-viewer@example.com", "role": "read"}).status_code == 200
    assert client.put(f"{base}/by-email", headers=owner, json={"email": "eligible-granted@example.com", "role": "edit"}).status_code == 200

    search = f"{base}/search?email=eligible"
    assert client.get(search).status_code == 401
    assert client.get(search, headers=viewer).status_code == 403
    assert client.get(search, headers=candidate).status_code == 404
    assert client.get(search, headers=other_owner).status_code == 404
    assert client.get(f"/workspaces/{other_space}/documents/{document_id}/permissions/search?email=eligible", headers=other_owner).status_code == 404
    assert client.get(f"{base}/search?email=el", headers=owner).status_code == 422
    assert client.get(f"{base}/search?email=%25%25%25", headers=owner).json() == []
    assert client.get(search, headers=admin).json() == [{"id": candidate_id, "email": "eligible-candidate@example.com"}]
    assert client.put(f"{base}/by-email", headers=admin, json={"email": "eligible-outside@example.com", "role": "admin"}).status_code == 404
    assert client.put(f"{base}/by-email", headers=admin, json={"email": "eligible-pending@example.com", "role": "read"}).status_code == 404
    assert client.get(f"/workspaces/{space}/documents/{document_id}", headers=candidate).status_code == 404
    granted = client.put(f"{base}/by-email", headers=admin, json={"email": "eligible-candidate@example.com", "role": "read"})
    assert granted.status_code == 200 and granted.json()["role"] == "read"
    assert client.get(search, headers=admin).json() == []
    assert client.get(f"/workspaces/{space}/documents/{document_id}", headers=candidate).status_code == 200


def test_soft_delete_keeps_history_and_audit_but_hides_every_route(client: TestClient, db_engine):
    _, owner = account(client, "deleted-owner@example.com", "manager")
    space = workspace(client, owner, "Deleted")
    collection = f"/workspaces/{space}/documents"
    created = client.post(collection, headers=owner, json={"title": "Draft", "content": "original"}).json()
    path = f"{collection}/{created['id']}"
    version_id = client.get(f"{path}/versions", headers=owner).json()[0]["id"]
    assert client.delete(path, headers=owner).status_code == 204
    for route in (path, f"{path}/versions", f"{path}/versions/{version_id}", f"{path}/diff?from=1&to=1", f"{path}/permissions"):
        assert client.get(route, headers=owner).status_code == 404
    assert client.patch(path, headers=owner, json={"expected_revision": 1, "content": "new"}).status_code == 404
    assert client.post(f"{path}/restore/{version_id}", headers=owner, json={"expected_revision": 1}).status_code == 404
    assert client.get(collection, headers=owner).json() == []
    with Session(db_engine) as db:
        assert db.get(Document, created["id"]).deleted_at is not None
        assert db.scalar(select(DocumentVersion).where(DocumentVersion.id == version_id)).content == "original"
        actions = db.scalars(select(AuditLog.action).where(AuditLog.resource_type == "document").order_by(AuditLog.id)).all()
    assert actions == ["document.create", "document.delete"]
