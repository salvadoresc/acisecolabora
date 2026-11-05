"""Run inside the Phase 2 backend container to check the deployed HTTP/WS proxy."""

import asyncio
import json
import time
from uuid import uuid4

import httpx
import websockets

BASE = "http://frontend/api"
WS_BASE = "ws://frontend/api"


async def event(socket, kind):
    for _ in range(8):
        message = json.loads(await asyncio.wait_for(socket.recv(), 5))
        if message.get("type") == kind:
            return message
    raise AssertionError(f"No {kind} event")


async def main():
    suffix = uuid4().hex[:12]
    with httpx.Client(base_url=BASE, timeout=10) as client:
        def account(label, account_type):
            email = f"phase2-{label}-{suffix}@example.com"
            response = client.post("/auth/register", json={"email": email, "password": "phase2-smoke-password", "account_type": account_type})
            response.raise_for_status()
            response = client.post("/auth/login", json={"email": email, "password": "phase2-smoke-password"})
            response.raise_for_status()
            return email, response.json()["access_token"]

        owner_email, owner_token = account("owner", "manager")
        editor_email, editor_token = account("editor", "collaborator")
        owner_headers = {"Authorization": f"Bearer {owner_token}"}
        editor_headers = {"Authorization": f"Bearer {editor_token}"}
        space = client.post("/workspaces", headers=owner_headers, json={"name": f"Phase 2 smoke {suffix}"})
        space.raise_for_status()
        workspace_id = space.json()["id"]
        member = client.post(f"/workspaces/{workspace_id}/users", headers=owner_headers, json={"email": editor_email})
        member.raise_for_status()
        document = client.post(f"/workspaces/{workspace_id}/documents", headers=owner_headers, json={"title": "Smoke document"})
        document.raise_for_status()
        document_id = document.json()["id"]
        editor_id = client.get("/auth/me", headers=editor_headers).json()["id"]
        grant = client.put(f"/workspaces/{workspace_id}/documents/{document_id}/permissions/{editor_id}", headers=owner_headers, json={"role": "edit"})
        grant.raise_for_status()
        print(f"Browser fixture: {owner_email} / {editor_email}, password phase2-smoke-password, workspace {workspace_id}, document {document_id}")

        path = f"/workspaces/{workspace_id}/documents/{document_id}"
        async with websockets.connect(WS_BASE + path + "/live") as first:
            await first.send(json.dumps({"type": "auth", "token": owner_token}))
            first_snapshot = await event(first, "snapshot")
            assert first_snapshot["document"]["revision"] == 1
            async with websockets.connect(WS_BASE + path + "/live") as second:
                await second.send(json.dumps({"type": "auth", "token": editor_token}))
                await event(second, "snapshot")
                joined = await event(first, "presence")
                while len(joined["users"]) < 2:
                    joined = await event(first, "presence")
                draft_started = time.monotonic()
                await second.send(json.dumps({"type": "draft", "base_revision": 1, "sequence": 1, "title": "Smoke document", "content": "live before Save"}))
                live_draft = await event(first, "draft")
                draft_latency = time.monotonic() - draft_started
                assert live_draft["content"] == "live before Save"
                assert live_draft["actor_id"] == editor_id and live_draft["base_revision"] == 1
                assert draft_latency < 1.0, f"Live draft propagation took {draft_latency:.3f}s"
                assert client.get(path, headers=owner_headers).json()["content"] != "live before Save"
                assert len(client.get(path + "/versions", headers=owner_headers).json()) == 1
                assert not any(row["action"] == "document.edit" for row in client.get(f"/workspaces/{workspace_id}/audit", headers=owner_headers).json())
                started = time.monotonic()
                await second.send(json.dumps({"type": "save", "request_id": "smoke-1", "expected_revision": 1, "title": "Smoke document", "content": "saved by editor"}))
                ack = await event(second, "ack")
                changed = await event(first, "changed")
                latency = time.monotonic() - started
                assert ack["document"]["revision"] == changed["document"]["revision"] == 2
                assert latency < 1.0, f"WebSocket propagation took {latency:.3f}s"
                await first.send(json.dumps({"type": "save", "request_id": "smoke-stale", "expected_revision": 1, "content": "stale"}))
                conflict = await event(first, "conflict")
                assert conflict["document"]["content"] == "saved by editor"
                response = client.patch(path, headers=owner_headers, json={"expected_revision": 2, "title": "Smoke document", "content": "saved over HTTP"})
                response.raise_for_status()
                assert response.json()["revision"] == 3
                first_update = await event(first, "changed")
                second_update = await event(second, "changed")
                assert first_update["document"]["content"] == second_update["document"]["content"] == "saved over HTTP"

        current = client.get(path, headers=owner_headers)
        current.raise_for_status()
        assert current.json()["content"] == "saved over HTTP"
        versions = client.get(path + "/versions", headers=owner_headers)
        versions.raise_for_status()
        assert len(versions.json()) == 3
        audit = client.get(f"/workspaces/{workspace_id}/audit", headers=owner_headers)
        audit.raise_for_status()
        assert any(row["action"] == "document.edit" for row in audit.json())
        print(f"PASS live draft without Save, proxy auth, two-user presence, WebSocket conflict, HTTP save and broadcast, persistence, versions, audit; draft propagation {draft_latency:.3f}s, saved propagation {latency:.3f}s")


if __name__ == "__main__":
    asyncio.run(main())
