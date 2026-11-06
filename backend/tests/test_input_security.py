"""Regression checks for untrusted HTTP and WebSocket input."""

import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.body_limit import DOCUMENT_BODY_BYTES, STANDARD_BODY_BYTES
from app.collaboration import MAX_MESSAGE_BYTES
from test_collaboration import enter, live_path, setup_document
from test_documents import account, client, db_engine, workspace  # noqa: F401


def test_sql_and_html_syntax_round_trip_as_document_text(client: TestClient):
    _, owner = account(client, "input-owner@example.com", "manager")
    space = workspace(client, owner, "'; DROP TABLE workspaces; --")
    content = "Robert'); DROP TABLE users; --\n<script>globalThis.injected=true</script>\n<img src=x onerror=alert(1)>"
    title = "<svg onload=alert(1)>"
    created = client.post(f"/workspaces/{space}/documents", headers=owner,
                          json={"title": title, "content": content})
    assert created.status_code == 201
    path = f"/workspaces/{space}/documents/{created.json()['id']}"
    assert created.json()["content"] == content
    assert created.json()["title"] == title
    assert client.get(path, headers=owner).json()["content"] == content
    version = client.get(f"{path}/versions", headers=owner).json()[0]
    assert client.get(f"{path}/versions/{version['id']}", headers=owner).json()["content"] == content
    assert client.get("/workspaces", headers=owner).status_code == 200
    assert client.get("/auth/me", headers=owner).status_code == 200


def test_protected_document_fields_cannot_be_overwritten(client: TestClient):
    owner_id, owner = account(client, "protected-owner@example.com", "manager")
    space = workspace(client, owner, "Protected")
    created = client.post(f"/workspaces/{space}/documents", headers=owner,
                          json={"title": "Original", "content": "Original"}).json()
    path = f"/workspaces/{space}/documents/{created['id']}"
    for protected in ({"workspace_id": 999}, {"created_by": 999}, {"revision": 99}, {"role": "admin"}):
        response = client.patch(path, headers=owner,
                                json={"expected_revision": 1, "content": "Injected", **protected})
        assert response.status_code == 422
    current = client.get(path, headers=owner).json()
    assert current["content"] == "Original"
    assert current["revision"] == 1
    assert current["created_by"] == owner_id
    assert current["workspace_id"] == space
    assert len(client.get(f"{path}/versions", headers=owner).json()) == 1


def test_login_and_change_password_reject_oversized_passwords(client: TestClient):
    _, owner = account(client, "password-limit@example.com", "manager")
    assert client.post("/auth/login", json={"email": "password-limit@example.com", "password": "x" * 129}).status_code == 422
    assert client.post("/auth/change-password", headers=owner,
                       json={"current_password": "x" * 129, "new_password": "another-long-password"}).status_code == 422
    assert client.post("/auth/login", json={"email": "password-limit@example.com",
                                           "password": "a-long-test-password"}).status_code == 200


def test_http_body_limit_rejects_large_standard_and_document_requests(client: TestClient):
    assert client.post("/auth/login", content=b"x" * (STANDARD_BODY_BYTES + 1),
                       headers={"content-type": "application/json"}).status_code == 413
    _, owner = account(client, "body-limit@example.com", "manager")
    space = workspace(client, owner, "Bounded")
    collection = f"/workspaces/{space}/documents"
    assert client.post(collection, headers=owner, content=b"x" * (DOCUMENT_BODY_BYTES + 1),
                       ).status_code == 413
    assert client.get(collection, headers=owner).json() == []


def test_http_body_limit_applies_to_streamed_requests(client: TestClient):
    chunks = (b"x" * 40_000 for _ in range(2))
    response = client.post("/auth/login", content=chunks, headers={"content-type": "application/json"})
    assert response.status_code == 413


def test_maximum_valid_document_can_pass_http_limit(client: TestClient):
    _, owner = account(client, "max-document@example.com", "manager")
    space = workspace(client, owner, "Max document")
    content = "😀" * 1_000_000
    payload = json.dumps({"title": "Maximum", "content": content}).encode("utf-8")
    assert 12_000_000 < len(payload) < DOCUMENT_BODY_BYTES
    response = client.post(f"/workspaces/{space}/documents", headers={**owner, "content-type": "application/json"},
                           content=payload)
    assert response.status_code == 201
    assert response.json()["content"] == content


@pytest.mark.parametrize("raw", ["{bad", "[]", "42", "null", '"string"'])
def test_websocket_closes_invalid_json_or_non_object(client: TestClient, raw: str):
    data = setup_document(client)
    path = live_path(data["space"], data["document"]["id"])
    with client.websocket_connect(path) as socket:
        enter(socket, data["editor"][1])
        socket.send_text(raw)
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == 1008
    assert client.get(data["base"], headers=data["owner"][1]).json()["content"] == "initial"


def test_websocket_closes_oversized_message(client: TestClient):
    data = setup_document(client)
    path = live_path(data["space"], data["document"]["id"])
    with client.websocket_connect(path) as socket:
        enter(socket, data["editor"][1])
        socket.send_text("x" * (MAX_MESSAGE_BYTES + 1))
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == 1008
    assert client.get(data["base"], headers=data["owner"][1]).json()["revision"] == 1


def test_websocket_rejects_extra_fields_and_remains_usable(client: TestClient):
    data = setup_document(client)
    path = live_path(data["space"], data["document"]["id"])
    with client.websocket_connect(path) as socket:
        enter(socket, data["editor"][1])
        socket.send_json({"type": "draft", "base_revision": 1, "sequence": 1,
                          "title": "Shared", "content": "Bad", "actor_id": data["owner"][0]})
        assert socket.receive_json() == {"type": "error", "code": "invalid_message"}
        socket.send_json({"type": "draft", "base_revision": 1, "sequence": 1,
                          "title": "Shared", "content": "Still works"})
        assert socket.receive_json() == {"type": "draft_ack", "sequence": 1}
    assert client.get(data["base"], headers=data["owner"][1]).json()["content"] == "initial"
