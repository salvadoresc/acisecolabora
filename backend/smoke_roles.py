"""Verify mixed workspace roles through the deployed Phase 2 HTTP/WebSocket proxy."""

import asyncio
import json
from uuid import uuid4

import httpx
import websockets


BASE = "http://frontend/api"
WS_BASE = "ws://frontend/api"
PASSWORD = "phase2-smoke-password"


async def receive(socket, event_type: str) -> dict:
    for _ in range(8):
        event = json.loads(await asyncio.wait_for(socket.recv(), 5))
        if event.get("type") == event_type:
            return event
    raise AssertionError(f"No {event_type} event received")


async def main() -> None:
    suffix = uuid4().hex[:12]
    with httpx.Client(base_url=BASE, timeout=10) as client:
        def account(name: str, account_type: str) -> tuple[int, dict[str, str]]:
            email = f"roles-{name}-{suffix}@example.com"
            created = client.post("/auth/register", json={"email": email, "password": PASSWORD, "account_type": account_type})
            created.raise_for_status()
            login = client.post("/auth/login", json={"email": email, "password": PASSWORD})
            login.raise_for_status()
            return created.json()["id"], {"Authorization": f"Bearer {login.json()['access_token']}"}

        pedro_id, pedro = account("pedro", "manager")
        pablo_id, pablo = account("pablo", "collaborator")
        cantera = client.post("/workspaces", headers=pedro, json={"name": f"Cantera {suffix}"})
        cantera.raise_for_status()
        cantera_id = cantera.json()["id"]
        dino = client.post(f"/workspaces/{cantera_id}/documents", headers=pedro, json={"title": "Dino", "content": "initial"})
        dino.raise_for_status()
        dino_id = dino.json()["id"]
        assert client.get(f"/workspaces/{cantera_id}/documents/{dino_id}", headers=pablo).status_code == 404

        invitation = client.post(f"/workspaces/{cantera_id}/invitations", headers=pedro,
                                 json={"email": f"roles-pablo-{suffix}@example.com"})
        invitation.raise_for_status()
        assert client.get(f"/workspaces/{cantera_id}", headers=pablo).status_code == 404
        accepted = client.post(f"/inbox/invitations/{invitation.json()['id']}/accept", headers=pablo)
        accepted.raise_for_status()
        assert client.get(f"/workspaces/{cantera_id}/documents/{dino_id}", headers=pablo).status_code == 404
        grant = client.put(f"/workspaces/{cantera_id}/documents/{dino_id}/permissions/{pablo_id}",
                           headers=pedro, json={"role": "edit"})
        grant.raise_for_status()
        assert grant.json()["role"] == "edit"

        pablo_space = client.post("/workspaces", headers=pablo, json={"name": f"Pablo {suffix}"})
        pablo_space.raise_for_status()
        pablo_space_id = pablo_space.json()["id"]
        assert pablo_space.json()["role"] == "manager" and pablo_space.json()["owner_id"] == pablo_id
        pablo_spaces = {item["id"]: item["role"] for item in client.get("/workspaces", headers=pablo).json()}
        assert pablo_spaces[cantera_id] == "collaborator" and pablo_spaces[pablo_space_id] == "manager"
        assert client.get(f"/workspaces/{cantera_id}/documents/{dino_id}", headers=pablo).json()["role"] == "edit"
        assert client.get(f"/workspaces/{cantera_id}/users", headers=pablo).status_code == 403
        assert client.get(f"/workspaces/{cantera_id}/audit", headers=pablo).status_code == 403
        assert client.get(f"/workspaces/{pablo_space_id}/users", headers=pedro).status_code == 404

        pablo_doc = client.post(f"/workspaces/{pablo_space_id}/documents", headers=pablo,
                                json={"title": "Pablo's notes", "content": "owned by Pablo"})
        pablo_doc.raise_for_status()
        pablo_doc_id = pablo_doc.json()["id"]
        assert client.get(f"/workspaces/{pablo_space_id}/documents/{pablo_doc_id}", headers=pedro).status_code == 404
        invited_pedro = client.post(f"/workspaces/{pablo_space_id}/invitations", headers=pablo,
                                    json={"email": f"roles-pedro-{suffix}@example.com"})
        invited_pedro.raise_for_status()
        client.post(f"/inbox/invitations/{invited_pedro.json()['id']}/accept", headers=pedro).raise_for_status()
        client.put(f"/workspaces/{pablo_space_id}/documents/{pablo_doc_id}/permissions/{pedro_id}",
                   headers=pablo, json={"role": "read"}).raise_for_status()
        pedro_spaces = {item["id"]: item["role"] for item in client.get("/workspaces", headers=pedro).json()}
        assert pedro_spaces[cantera_id] == "manager" and pedro_spaces[pablo_space_id] == "collaborator"
        assert client.get(f"/workspaces/{pablo_space_id}/documents/{pablo_doc_id}", headers=pedro).json()["role"] == "read"
        assert client.get(f"/workspaces/{pablo_space_id}/users", headers=pedro).status_code == 403
        assert client.patch(f"/workspaces/{pablo_space_id}/documents/{pablo_doc_id}", headers=pedro,
                            json={"expected_revision": 1, "content": "forbidden"}).status_code == 403
        assert client.get(f"/workspaces/{cantera_id}/documents/{pablo_doc_id}", headers=pedro).status_code == 404

        ws_path = f"/workspaces/{pablo_space_id}/documents/{pablo_doc_id}/live"
        async with websockets.connect(WS_BASE + ws_path) as reader, websockets.connect(WS_BASE + ws_path) as owner:
            await reader.send(json.dumps({"type": "auth", "token": pedro["Authorization"].split()[1]}))
            assert (await receive(reader, "snapshot"))["document"]["role"] == "read"
            await owner.send(json.dumps({"type": "auth", "token": pablo["Authorization"].split()[1]}))
            assert (await receive(owner, "snapshot"))["document"]["role"] == "admin"
            await reader.send(json.dumps({"type": "draft", "base_revision": 1, "sequence": 1,
                                          "title": "Pablo's notes", "content": "not allowed"}))
            assert (await receive(reader, "error"))["code"] == "forbidden"
            await owner.send(json.dumps({"type": "draft", "base_revision": 1, "sequence": 1,
                                         "title": "Pablo's notes", "content": "live from Pablo"}))
            assert (await receive(reader, "draft"))["content"] == "live from Pablo"

        saved = client.patch(f"/workspaces/{cantera_id}/documents/{dino_id}", headers=pablo,
                             json={"expected_revision": 1, "content": "Pablo edited Dino"})
        saved.raise_for_status()
        assert saved.json()["revision"] == 2
        assert len(client.get(f"/workspaces/{cantera_id}/documents/{dino_id}/versions", headers=pedro).json()) == 2
        audit = client.get(f"/workspaces/{cantera_id}/audit", headers=pedro)
        audit.raise_for_status()
        assert any(row["action"] == "document.edit" and row["actor_id"] == pablo_id for row in audit.json())
        print("PASS mixed roles, invitations, owner isolation, document grants, WebSocket read/edit, versions and audit")


if __name__ == "__main__":
    asyncio.run(main())
