"""Ephemeral draft delivery must not bypass document authorization or durable CAS."""

from time import perf_counter

import pytest
from fastapi.testclient import TestClient
from app import collaboration
from test_collaboration import enter, live_path, setup_document
from test_documents import client, db_engine  # noqa: F401


@pytest.fixture(autouse=True)
def clear_rooms():
    collaboration.hub.rooms.clear()
    collaboration.hub.loop = None
    yield
    collaboration.hub.rooms.clear()
    collaboration.hub.loop = None


def receive(socket, wanted: str) -> dict:
    for _ in range(8):
        message = socket.receive_json()
        if message["type"] == wanted:
            return message
        assert message["type"] in {"presence", "draft_clear"}, message
    pytest.fail(f"No {wanted} event received")


def draft(sequence: int, content: str, revision: int = 1) -> dict:
    return {
        "type": "draft", "base_revision": revision, "sequence": sequence,
        "title": "Shared", "content": content,
    }


def edit_audit(client: TestClient, data: dict) -> list[dict]:
    rows = client.get(f"/workspaces/{data['space']}/audit", headers=data["owner"][1]).json()
    return [row for row in rows if row["action"] == "document.edit" and row["resource_id"] == data["document"]["id"]]


def test_draft_reaches_owner_and_reader_under_one_second_without_persistence(client: TestClient):
    data = setup_document(client)
    path = live_path(data["space"], data["document"]["id"])
    with client.websocket_connect(path) as owner, client.websocket_connect(path) as reader, client.websocket_connect(path) as editor:
        enter(owner, data["owner"][1])
        enter(reader, data["reader"][1])
        own_snapshot = enter(editor, data["editor"][1])
        assert own_snapshot["drafts"] == []
        started = perf_counter()
        editor.send_json(draft(1, "typing now\nsecond line"))
        ack = receive(editor, "draft_ack")
        owner_event = receive(owner, "draft")
        reader_event = receive(reader, "draft")
        assert perf_counter() - started < 1.0, "Local TestClient draft delivery exceeded one second"
        assert ack["sequence"] == 1
        for event in (owner_event, reader_event):
            assert event["document_id"] == data["document"]["id"]
            assert event["actor_id"] == data["editor"][0]
            assert event["author_email"] == "live-editor@example.com"
            assert event["session_id"] == own_snapshot["session_id"]
            assert event["base_revision"] == 1
            assert event["sequence"] == 1
            assert event["content"] == "typing now\nsecond line"
        current = client.get(data["base"], headers=data["owner"][1]).json()
        assert current["revision"] == 1 and current["content"] == "initial"
        assert len(client.get(f"{data['base']}/versions", headers=data["owner"][1]).json()) == 1
        assert edit_audit(client, data) == []


def test_simultaneous_drafts_remain_distinct_and_save_uses_cas(client: TestClient):
    data = setup_document(client)
    path = live_path(data["space"], data["document"]["id"])
    with client.websocket_connect(path) as owner, client.websocket_connect(path) as editor:
        owner_snapshot = enter(owner, data["owner"][1])
        editor_snapshot = enter(editor, data["editor"][1])
        owner.send_json(draft(1, "owner draft"))
        receive(owner, "draft_ack")
        owner_at_editor = receive(editor, "draft")
        editor.send_json(draft(1, "editor draft"))
        receive(editor, "draft_ack")
        editor_at_owner = receive(owner, "draft")
        assert owner_at_editor["content"] == "owner draft"
        assert editor_at_owner["content"] == "editor draft"
        assert owner_at_editor["session_id"] == owner_snapshot["session_id"]
        assert editor_at_owner["session_id"] == editor_snapshot["session_id"]
        assert owner_at_editor["session_id"] != editor_at_owner["session_id"]
        assert edit_audit(client, data) == []

        saved = client.patch(data["base"], headers=data["owner"][1], json={"expected_revision": 1, "content": "owner draft"})
        assert saved.status_code == 200 and saved.json()["revision"] == 2
        assert receive(editor, "changed")["document"]["content"] == "owner draft"
        stale = client.patch(data["base"], headers=data["editor"][1], json={"expected_revision": 1, "content": "editor draft"})
        assert stale.status_code == 409
    assert len(client.get(f"{data['base']}/versions", headers=data["owner"][1]).json()) == 2
    assert len(edit_audit(client, data)) == 1


def test_reader_cannot_emit_and_spoofed_or_malformed_drafts_are_rejected(client: TestClient):
    data = setup_document(client)
    path = live_path(data["space"], data["document"]["id"])
    with client.websocket_connect(path) as reader:
        enter(reader, data["reader"][1])
        reader.send_json(draft(1, "not allowed"))
        denied = receive(reader, "error")
        assert denied["code"] == "forbidden"
    with client.websocket_connect(path) as editor:
        enter(editor, data["editor"][1])
        editor.send_json({**draft(1, "forged"), "actor_id": data["owner"][0], "role": "admin"})
        assert receive(editor, "error")["code"] == "invalid_message"
        editor.send_json({"type": "draft", "sequence": 2, "content": "missing base"})
        assert receive(editor, "error")["code"] == "invalid_message"
    assert client.get(data["base"], headers=data["owner"][1]).json()["content"] == "initial"


def test_draft_is_scoped_to_document_and_cleared_after_disconnect(client: TestClient):
    data = setup_document(client)
    other = client.post(f"/workspaces/{data['space']}/documents", headers=data["owner"][1], json={"title": "Other"}).json()
    first_path = live_path(data["space"], data["document"]["id"])
    other_path = live_path(data["space"], other["id"])
    with client.websocket_connect(first_path) as editor:
        enter(editor, data["editor"][1])
        editor.send_json(draft(1, "temporary"))
        receive(editor, "draft_ack")
        with client.websocket_connect(first_path) as owner:
            snapshot = enter(owner, data["owner"][1])
            assert len(snapshot["drafts"]) == 1
            assert snapshot["drafts"][0]["content"] == "temporary"
        with client.websocket_connect(other_path) as other_socket:
            assert enter(other_socket, data["owner"][1])["drafts"] == []
    with client.websocket_connect(first_path) as reconnected:
        assert enter(reconnected, data["editor"][1])["drafts"] == []


def test_revocation_blocks_draft_from_active_socket(client: TestClient):
    data = setup_document(client)
    path = live_path(data["space"], data["document"]["id"])
    with client.websocket_connect(path) as editor:
        enter(editor, data["editor"][1])
        assert client.delete(f"{data['base']}/permissions/{data['editor'][0]}", headers=data["owner"][1]).status_code == 204
        editor.send_json(draft(1, "revoked"))
        assert receive(editor, "access_lost")["type"] == "access_lost"
    assert edit_audit(client, data) == []
