"""Multiuser checks for the live document protocol and its durable state."""

from time import perf_counter

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import collaboration
from test_documents import account, add_member, client, db_engine, workspace  # noqa: F401


@pytest.fixture(autouse=True)
def clear_live_sessions():
    collaboration.hub.rooms.clear()
    collaboration.hub.loop = None
    yield
    collaboration.hub.rooms.clear()
    collaboration.hub.loop = None


def token(headers: dict[str, str]) -> str:
    return headers["Authorization"].removeprefix("Bearer ")


def live_path(space_id: int, document_id: int) -> str:
    return f"/workspaces/{space_id}/documents/{document_id}/live"


def enter(socket, headers: dict[str, str]) -> dict:
    socket.send_json({"type": "auth", "token": token(headers)})
    snapshot = socket.receive_json()
    assert snapshot["type"] == "snapshot"
    presence = socket.receive_json()
    assert presence["type"] == "presence"
    return snapshot


def receive_event(socket, event_type: str) -> dict:
    # Presence can be queued while another session joins or leaves.
    for _ in range(4):
        event = socket.receive_json()
        if event["type"] == event_type:
            return event
        assert event["type"] == "presence", event
    pytest.fail(f"No {event_type} event received")


def setup_document(client: TestClient):
    owner_id, owner = account(client, "live-owner@example.com", "manager")
    editor_id, editor = account(client, "live-editor@example.com")
    reader_id, reader = account(client, "live-reader@example.com")
    outsider_id, outsider = account(client, "live-outsider@example.com")
    space_id = workspace(client, owner, "Live workspace")
    other_space_id = workspace(client, account(client, "other-owner@example.com", "manager")[1], "Other")
    for email in ("live-editor@example.com", "live-reader@example.com"):
        add_member(client, space_id, owner, email)
    document = client.post(
        f"/workspaces/{space_id}/documents", headers=owner,
        json={"title": "Shared", "content": "initial"},
    ).json()
    base = f"/workspaces/{space_id}/documents/{document['id']}"
    assert client.put(f"{base}/permissions/{editor_id}", headers=owner, json={"role": "edit"}).status_code == 200
    assert client.put(f"{base}/permissions/{reader_id}", headers=owner, json={"role": "read"}).status_code == 200
    return {
        "owner": (owner_id, owner), "editor": (editor_id, editor),
        "reader": (reader_id, reader), "outsider": (outsider_id, outsider),
        "space": space_id, "other_space": other_space_id,
        "document": document, "base": base,
    }


def test_live_requires_valid_identity_and_document_access(client: TestClient):
    data = setup_document(client)
    path = live_path(data["space"], data["document"]["id"])
    with client.websocket_connect(path) as socket:
        socket.send_json({"type": "auth", "token": "invalid"})
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
    with client.websocket_connect(path) as socket:
        socket.send_json({"type": "auth", "token": token(data["outsider"][1])})
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
    wrong_space = live_path(data["other_space"], data["document"]["id"])
    with client.websocket_connect(wrong_space) as socket:
        socket.send_json({"type": "auth", "token": token(data["owner"][1])})
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()


def test_reader_can_observe_but_cannot_save(client: TestClient):
    data = setup_document(client)
    path = live_path(data["space"], data["document"]["id"])
    with client.websocket_connect(path) as socket:
        snapshot = enter(socket, data["reader"][1])
        assert snapshot["document"]["role"] == "read"
        socket.send_json({"type": "save", "request_id": "read-denied", "expected_revision": 1, "content": "bad"})
        error = socket.receive_json()
        assert error == {"type": "error", "code": "forbidden", "request_id": "read-denied"}
    assert client.get(data["base"], headers=data["owner"][1]).json()["content"] == "initial"
    assert len(client.get(f"{data['base']}/versions", headers=data["owner"][1]).json()) == 1


def test_live_rejects_identity_and_role_fields_in_save(client: TestClient):
    data = setup_document(client)
    path = live_path(data["space"], data["document"]["id"])
    with client.websocket_connect(path) as socket:
        enter(socket, data["editor"][1])
        socket.send_json({
            "type": "save", "request_id": "spoofed", "expected_revision": 1,
            "content": "untrusted", "user_id": data["owner"][0], "role": "admin",
        })
        error = socket.receive_json()
        assert error["type"] == "error" and error["code"] == "invalid_message"
    assert client.get(data["base"], headers=data["owner"][1]).json()["revision"] == 1


def test_two_users_presence_propagation_conflict_history_and_reconnect(client: TestClient):
    data = setup_document(client)
    path = live_path(data["space"], data["document"]["id"])
    owner_id, owner = data["owner"]
    editor_id, editor = data["editor"]
    with client.websocket_connect(path) as first:
        assert enter(first, owner)["document"]["revision"] == 1
        with client.websocket_connect(path) as second:
            second_snapshot = enter(second, editor)
            assert second_snapshot["document"]["revision"] == 1
            assert {item["id"] for item in second_snapshot["presence"]} == {owner_id}
            joined = first.receive_json()
            if {item["id"] for item in joined["users"]} == {owner_id}:
                joined = first.receive_json()
            assert joined["type"] == "presence"
            assert {item["id"] for item in joined["users"]} == {owner_id, editor_id}

            start = perf_counter()
            first.send_json({"type": "save", "request_id": "one", "expected_revision": 1, "content": "owner edit"})
            ack = receive_event(first, "ack")
            assert ack["type"] == "ack" and ack["request_id"] == "one"
            assert ack["document"]["revision"] == 2
            changed = receive_event(second, "changed")
            assert perf_counter() - start < 1.0, "Local TestClient save-to-peer propagation exceeded one second"
            assert changed["type"] == "changed" and changed["actor_id"] == owner_id
            assert changed["document"]["content"] == "owner edit"

            second.send_json({"type": "save", "request_id": "stale", "expected_revision": 1, "content": "stale edit"})
            conflict = receive_event(second, "conflict")
            assert conflict["type"] == "conflict" and conflict["request_id"] == "stale"
            assert conflict["document"]["revision"] == 2
            assert conflict["document"]["content"] == "owner edit"

            second.send_json({"type": "save", "request_id": "resolved", "expected_revision": 2, "content": "resolved edit"})
            resolved = receive_event(second, "ack")
            assert resolved["type"] == "ack" and resolved["document"]["revision"] == 3
            changed_again = receive_event(first, "changed")
            assert changed_again["type"] == "changed" and changed_again["document"]["content"] == "resolved edit"

    persisted = client.get(data["base"], headers=owner).json()
    assert persisted["revision"] == 3 and persisted["content"] == "resolved edit"
    versions = client.get(f"{data['base']}/versions", headers=owner).json()
    assert [item["version_number"] for item in versions] == [1, 2, 3]
    audit = client.get(f"/workspaces/{data['space']}/audit", headers=owner).json()
    edits = [row for row in audit if row["action"] == "document.edit" and row["resource_id"] == data["document"]["id"]]
    assert len(edits) == 2
    with client.websocket_connect(path) as reconnected:
        snapshot = enter(reconnected, editor)
        assert snapshot["document"]["revision"] == 3
        assert snapshot["document"]["content"] == "resolved edit"


def test_live_access_is_revoked_during_session(client: TestClient):
    data = setup_document(client)
    path = live_path(data["space"], data["document"]["id"])
    with client.websocket_connect(path) as socket:
        enter(socket, data["editor"][1])
        assert client.delete(f"{data['base']}/permissions/{data['editor'][0]}", headers=data["owner"][1]).status_code == 204
        socket.send_json({"type": "save", "request_id": "revoked", "expected_revision": 1, "content": "forbidden"})
        assert socket.receive_json()["type"] == "access_lost"
    assert client.get(data["base"], headers=data["owner"][1]).json()["content"] == "initial"
