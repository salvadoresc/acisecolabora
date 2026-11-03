import os
from datetime import datetime, timedelta, timezone

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ.setdefault("JWT_SECRET", "test-only-jwt-secret-never-deploy")

import jwt
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import AuditLog, User
from app.security import verify_password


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


def register(client: TestClient, email: str, account_type: str = "collaborator") -> dict:
    response = client.post("/auth/register", json={"email": email, "password": "a-long-test-password", "account_type": account_type})
    assert response.status_code == 201
    return response.json()


def auth(client: TestClient, email: str) -> dict[str, str]:
    response = client.post("/auth/login", json={"email": email, "password": "a-long-test-password"})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_registration_login_and_authentication(client: TestClient, db_engine):
    assert client.get("/auth/me").status_code == 401
    assert client.get("/workspaces").status_code == 401
    assert client.post("/auth/register", json={"email": "a@example.com", "password": "short", "account_type": "manager"}).status_code == 422
    assert client.post("/auth/register", json={"email": "a@example.com", "password": "a-long-test-password", "account_type": "owner"}).status_code == 422
    user = register(client, "Manager@Example.com", "manager")
    assert user["email"] == "manager@example.com"
    assert "password_hash" not in user
    with Session(db_engine) as db:
        stored = db.get(User, user["id"])
        assert stored.password_hash.startswith("$argon2")
        assert verify_password("a-long-test-password", stored.password_hash)
        assert not verify_password("wrong", stored.password_hash)
    assert client.post("/auth/register", json={"email": "manager@example.com", "password": "a-long-test-password", "account_type": "manager"}).status_code == 409
    assert client.post("/auth/login", json={"email": "manager@example.com", "password": "wrong"}).status_code == 401
    headers = auth(client, "manager@example.com")
    assert client.get("/auth/me", headers=headers).json()["id"] == user["id"]
    assert client.get("/auth/me", headers={"Authorization": "Bearer invalid"}).status_code == 401
    malformed_token = jwt.encode({"exp": datetime.now(timezone.utc) + timedelta(minutes=1)}, os.environ["JWT_SECRET"], algorithm="HS256")
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {malformed_token}"}).status_code == 401
    expired_token = jwt.encode({"sub": str(user["id"]), "exp": datetime.now(timezone.utc) - timedelta(seconds=1)}, os.environ["JWT_SECRET"], algorithm="HS256")
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {expired_token}"}).status_code == 401
    assert client.post("/auth/register", json={"email": "extra@example.com", "password": "a-long-test-password", "account_type": "collaborator", "is_admin": True}).status_code == 422


def test_workspace_isolation_and_manager_authority(client: TestClient, db_engine):
    manager_a = register(client, "manager-a@example.com", "manager")
    register(client, "manager-b@example.com", "manager")
    collaborator = register(client, "collab@example.com")
    a = auth(client, "manager-a@example.com")
    b = auth(client, "manager-b@example.com")
    c = auth(client, "collab@example.com")

    assert client.post("/workspaces", headers=c, json={"name": "Invalid"}).status_code == 403
    workspace_a = client.post("/workspaces", headers=a, json={"name": "Workspace A"}).json()
    workspace_b = client.post("/workspaces", headers=b, json={"name": "Workspace B"}).json()
    assert workspace_a["owner_id"] == manager_a["id"]
    assert [item["id"] for item in client.get("/workspaces", headers=a).json()] == [workspace_a["id"]]
    assert [item["id"] for item in client.get("/workspaces", headers=b).json()] == [workspace_b["id"]]
    assert client.get(f"/workspaces/{workspace_b['id']}", headers=a).status_code == 404
    assert client.get(f"/workspaces/{workspace_a['id']}/users", headers=b).status_code == 404
    assert client.post(f"/workspaces/{workspace_a['id']}/users", headers=b, json={"email": "collab@example.com"}).status_code == 404

    added = client.post(f"/workspaces/{workspace_a['id']}/users", headers=a, json={"email": "collab@example.com"})
    assert added.status_code == 201
    assert added.json()["user_id"] == collaborator["id"]
    assert client.get(f"/workspaces/{workspace_a['id']}", headers=c).status_code == 200
    assert client.get(f"/workspaces/{workspace_b['id']}", headers=c).status_code == 404
    assert [item["id"] for item in client.get("/workspaces", headers=c).json()] == [workspace_a["id"]]
    assert client.get(f"/workspaces/{workspace_a['id']}/users", headers=c).status_code == 403
    assert client.delete(f"/workspaces/{workspace_a['id']}/users/{collaborator['id']}", headers=c).status_code == 403
    assert client.delete(f"/workspaces/{workspace_a['id']}/users/{collaborator['id']}", headers=b).status_code == 404
    assert client.post(f"/workspaces/{workspace_a['id']}/users", headers=c, json={"email": "manager-b@example.com"}).status_code == 403
    assert client.post(f"/workspaces/{workspace_a['id']}/users", headers=a, json={"email": "manager-b@example.com"}).status_code == 404
    assert client.post(f"/workspaces/{workspace_a['id']}/users", headers=a, json={"email": "collab@example.com"}).status_code == 409

    assert client.delete(f"/workspaces/{workspace_a['id']}/users/{manager_a['id']}", headers=a).status_code == 400
    assert client.delete(f"/workspaces/{workspace_a['id']}/users/{collaborator['id']}", headers=a).status_code == 204
    assert client.get(f"/workspaces/{workspace_a['id']}", headers=c).status_code == 404
    assert client.get(f"/workspaces/{workspace_a['id']}/users", headers=c).status_code == 404
    assert client.get("/workspaces", headers=c).json() == []
    with Session(db_engine) as db:
        actions = db.scalars(select(AuditLog.action).order_by(AuditLog.id)).all()
    assert actions == ["workspace.create", "workspace.create", "member.add", "member.remove"]


def test_manager_creates_collaborator_in_one_workspace(client: TestClient, db_engine):
    register(client, "owner-a@example.com", "manager")
    register(client, "owner-b@example.com", "manager")
    register(client, "existing@example.com")
    a = auth(client, "owner-a@example.com")
    b = auth(client, "owner-b@example.com")
    c = auth(client, "existing@example.com")
    space_a = client.post("/workspaces", headers=a, json={"name": "A"}).json()["id"]
    space_b = client.post("/workspaces", headers=b, json={"name": "B"}).json()["id"]
    path = f"/workspaces/{space_a}/users/create"
    payload = {"email": "New@Example.com", "password": "initial-password-123"}

    assert client.post(path, json=payload).status_code == 401
    assert client.post(path, headers=c, json=payload).status_code == 404
    assert client.post(path, headers=b, json=payload).status_code == 404
    assert client.post(path, headers=a, json={**payload, "account_type": "manager"}).status_code == 422
    assert client.post(path, headers=a, json={**payload, "password": "short"}).status_code == 422
    assert client.post(path, headers=a, json={**payload, "email": "existing@example.com"}).status_code == 409
    assert client.get(f"/workspaces/{space_a}", headers=c).status_code == 404

    created = client.post(path, headers=a, json=payload)
    assert created.status_code == 201
    member = created.json()
    assert member["email"] == "new@example.com"
    assert member["account_type"] == "collaborator"
    assert member["status"] == "active"
    assert "password" not in member and "password_hash" not in member
    with Session(db_engine) as db:
        account = db.get(User, member["user_id"])
        assert account.password_hash.startswith("$argon2")
        assert verify_password(payload["password"], account.password_hash)
        assert db.scalar(select(AuditLog).where(AuditLog.workspace_id == space_a, AuditLog.action == "member.add", AuditLog.resource_id == account.id)) is not None

    assert client.post(path, headers=a, json=payload).status_code == 409
    with Session(db_engine) as db:
        assert len(db.scalars(select(User).where(User.email == "new@example.com")).all()) == 1
        assert len(db.scalars(select(AuditLog).where(AuditLog.workspace_id == space_a, AuditLog.action == "member.add")).all()) == 1
    login = client.post("/auth/login", json={"email": "new@example.com", "password": payload["password"]})
    assert login.status_code == 200
    new_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert [space["id"] for space in client.get("/workspaces", headers=new_headers).json()] == [space_a]
    assert client.get(f"/workspaces/{space_b}", headers=new_headers).status_code == 404
    assert client.post(path, headers=new_headers, json={"email": "forbidden@example.com", "password": payload["password"]}).status_code == 403
    document_id = client.post(f"/workspaces/{space_a}/documents", headers=a, json={"title": "Private", "content": "secret"}).json()["id"]
    assert client.get(f"/workspaces/{space_a}/documents", headers=new_headers).json() == []
    assert client.get(f"/workspaces/{space_a}/documents/{document_id}", headers=new_headers).status_code == 404
    assert any(item["user_id"] == member["user_id"] for item in client.get(f"/workspaces/{space_a}/users", headers=a).json())


@pytest.mark.parametrize("account_type", ["manager", "collaborator"])
def test_user_changes_only_own_password(client: TestClient, db_engine, account_type: str):
    user = register(client, f"{account_type}@example.com", account_type)
    other = register(client, "other@example.com")
    headers = auth(client, user["email"])
    path = "/auth/change-password"
    body = {"current_password": "a-long-test-password", "new_password": "a-new-long-password"}
    assert client.post(path, json=body).status_code == 401
    assert client.post(path, headers=headers, json={**body, "user_id": other["id"]}).status_code == 422
    assert client.post(path, headers=headers, json={**body, "new_password": "short"}).status_code == 422
    assert client.post(path, headers=headers, json={**body, "new_password": body["current_password"]}).status_code == 400
    assert client.post(path, headers=headers, json={**body, "current_password": "incorrect-password"}).status_code == 400
    changed = client.post(path, headers=headers, json=body)
    assert changed.status_code == 204 and changed.content == b""
    assert client.post("/auth/login", json={"email": user["email"], "password": body["current_password"]}).status_code == 401
    assert client.post("/auth/login", json={"email": user["email"], "password": body["new_password"]}).status_code == 200
    assert client.get("/auth/me", headers=headers).status_code == 200
    assert client.post("/auth/login", json={"email": other["email"], "password": body["current_password"]}).status_code == 200
    with Session(db_engine) as db:
        assert verify_password(body["new_password"], db.get(User, user["id"]).password_hash)


def test_initial_migration_creates_tables(tmp_path, monkeypatch):
    db_path = tmp_path / "migration.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+pysqlite:///{db_path.as_posix()}")
    command.upgrade(Config("alembic.ini"), "head")
    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    assert {"users", "workspaces", "workspace_members", "audit_logs", "documents", "document_permissions", "document_versions", "workspace_invitations", "notifications"}.issubset(inspect(engine).get_table_names())
    engine.dispose()


def test_collaborator_search_is_scoped_limited_and_manager_only(client: TestClient, db_engine):
    owner = register(client, "search-owner@example.com", "manager")
    register(client, "other-owner@example.com", "manager")
    active = register(client, "alex-active@example.com")
    a = auth(client, "search-owner@example.com")
    b = auth(client, "other-owner@example.com")
    c = auth(client, "alex-active@example.com")
    space = client.post("/workspaces", headers=a, json={"name": "Search"}).json()["id"]
    client.post(f"/workspaces/{space}/users", headers=a, json={"email": active["email"]})
    with Session(db_engine) as db:
        db.add_all(User(email=f"alex-{index:02d}@example.com", password_hash="test", account_type="collaborator") for index in range(12))
        db.commit()
    path = f"/workspaces/{space}/users/search"
    assert client.get(f"{path}?email=alex").status_code == 401
    assert client.get(f"{path}?email=alex", headers=b).status_code == 404
    assert client.get(f"{path}?email=alex", headers=c).status_code == 403
    assert client.get(f"{path}?email=al", headers=a).status_code == 422
    assert client.get(f"{path}?email=%25%25%25", headers=a).json() == []
    results = client.get(f"{path}?email=ALEX", headers=a)
    assert results.status_code == 200
    assert len(results.json()) == 10
    assert all(item["email"].startswith("alex-") for item in results.json())
    assert all(set(item) == {"id", "email"} for item in results.json())
    assert client.delete(f"/workspaces/{space}/users/{active['id']}", headers=a).status_code == 204
    assert client.get(f"{path}?email=alex-active", headers=a).json() == [{"id": active["id"], "email": active["email"]}]
