"""Exercise membership revocation through the deployed Phase 2 proxy.

Creates isolated synthetic accounts and workspaces; does not delete persisted data.
"""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
import websockets
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import engine
from app.models import DocumentPermission


BASE = "http://frontend/api"
PASSWORD = "security-smoke-password"


def main() -> None:
    suffix = uuid4().hex[:12]
    with httpx.Client(base_url=BASE, timeout=15) as client:
        def account(name: str, profile: str) -> tuple[int, dict[str, str], str]:
            email = f"revocation-{name}-{suffix}@example.com"
            created = client.post("/auth/register", json={"email": email, "password": PASSWORD,
                                                           "account_type": profile})
            created.raise_for_status()
            login = client.post("/auth/login", json={"email": email, "password": PASSWORD})
            login.raise_for_status()
            return created.json()["id"], {"Authorization": f"Bearer {login.json()['access_token']}"}, email

        owner_id, owner, _ = account("owner", "collaborator")
        member_id, member, member_email = account("member", "manager")
        own = client.post("/workspaces", headers=member, json={"name": f"Own {suffix}"})
        own.raise_for_status()
        own_id = own.json()["id"]
        own_doc = client.post(f"/workspaces/{own_id}/documents", headers=member,
                              json={"title": "Private", "content": "own"})
        own_doc.raise_for_status()
        space = client.post("/workspaces", headers=owner, json={"name": f"Revocation {suffix}"})
        space.raise_for_status()
        space_id = space.json()["id"]
        document = client.post(f"/workspaces/{space_id}/documents", headers=owner,
                               json={"title": "Shared", "content": "v1"})
        document.raise_for_status()
        doc_id = document.json()["id"]
        path = f"/workspaces/{space_id}/documents/{doc_id}"
        invitation = client.post(f"/workspaces/{space_id}/invitations", headers=owner,
                                 json={"email": member_email})
        invitation.raise_for_status()
        stale_id = invitation.json()["id"]
        assert client.post(f"/workspaces/{space_id}/users", headers=owner,
                           json={"email": member_email}).status_code == 201
        assert client.post(f"/inbox/invitations/{stale_id}/accept", headers=member).status_code == 409
        assert client.put(f"{path}/permissions/{member_id}", headers=owner,
                          json={"role": "edit"}).status_code == 200
        assert client.get(path, headers=member).json()["role"] == "edit"
        assert client.delete(f"/workspaces/{space_id}/users/{owner_id}", headers=owner).status_code == 400

        async def check_live_revocation() -> None:
            async with websockets.connect(f"ws://frontend/api{path}/live") as socket:
                await socket.send(json.dumps({"type": "auth", "token": member["Authorization"].split()[1]}))
                while True:
                    event = json.loads(await asyncio.wait_for(socket.recv(), 5))
                    if event.get("type") == "snapshot":
                        break
                assert event["document"]["role"] == "edit"
                assert client.delete(f"/workspaces/{space_id}/users/{member_id}", headers=owner).status_code == 204
                try:
                    await socket.send(json.dumps({"type": "draft", "base_revision": 1,
                                                  "sequence": 1, "title": "Shared", "content": "forbidden"}))
                    while True:
                        event = json.loads(await asyncio.wait_for(socket.recv(), 5))
                        if event.get("type") == "access_lost":
                            return
                except websockets.exceptions.ConnectionClosed as exc:
                    assert exc.code in (1008, 4403), exc

        asyncio.run(check_live_revocation())
        assert client.get(path, headers=member).status_code == 404
        assert client.get(f"/workspaces/{own_id}/documents/{own_doc.json()['id']}",
                          headers=member).status_code == 200
        assert client.post(f"/inbox/invitations/{stale_id}/accept", headers=member).status_code == 409
        # Emulate a residual grant left by an older removal, on this synthetic document only.
        with Session(engine) as db:
            db.add(DocumentPermission(document_id=doc_id, user_id=member_id, role="edit"))
            db.commit()
        fresh = client.post(f"/workspaces/{space_id}/invitations", headers=owner,
                            json={"email": member_email})
        fresh.raise_for_status()
        assert client.post(f"/inbox/invitations/{fresh.json()['id']}/accept", headers=member).status_code == 200
        assert client.get(f"/workspaces/{space_id}", headers=member).status_code == 200
        assert client.get(path, headers=member).status_code == 404
        with Session(engine) as db:
            assert db.scalar(select(DocumentPermission).where(
                DocumentPermission.document_id == doc_id,
                DocumentPermission.user_id == member_id,
            )) is None
        assert client.patch(path, headers=member,
                            json={"expected_revision": 1, "content": "forbidden"}).status_code == 404
        assert len(client.get(f"{path}/versions", headers=owner).json()) == 1
        audit = client.get(f"/workspaces/{space_id}/audit", headers=owner)
        audit.raise_for_status()
        actions = [row["action"] for row in audit.json()]
        assert "permission.revoke" in actions and "member.remove" in actions
        assert actions.index("permission.revoke") < actions.index("member.remove")
        assert "invitation.cancel" in actions
        assert client.get(f"/workspaces/{space_id}/audit", headers=member).status_code == 403
        assert client.put(f"{path}/permissions/{member_id}", headers=owner,
                          json={"role": "edit"}).status_code == 200
        assert client.get(path, headers=member).json()["role"] == "edit"

        # Race a direct add against acceptance of a pending invitation. Either may win;
        # the other must not create a second transition or preserve a usable stale invite.
        racer_id, racer, racer_email = account("racer", "collaborator")
        race_inv = client.post(f"/workspaces/{space_id}/invitations", headers=owner,
                               json={"email": racer_email})
        race_inv.raise_for_status()
        race_id = race_inv.json()["id"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            add = pool.submit(client.post, f"/workspaces/{space_id}/users", headers=owner,
                              json={"email": racer_email})
            accept = pool.submit(client.post, f"/inbox/invitations/{race_id}/accept", headers=racer)
            statuses = {add.result().status_code, accept.result().status_code}
        assert statuses in ({201, 409}, {200, 409}), statuses
        assert client.get(f"/workspaces/{space_id}", headers=racer).status_code == 200
        assert client.get(path, headers=racer).status_code == 404
        assert client.delete(f"/workspaces/{space_id}/users/{racer_id}", headers=owner).status_code == 204
        assert client.post(f"/inbox/invitations/{race_id}/accept", headers=racer).status_code == 409
        assert client.get(f"/workspaces/{space_id}", headers=racer).status_code == 404
        print("PASS revocation, stale invitations, re-entry, WebSocket, mixed roles, isolation, audit, versions and concurrent invite/add")


if __name__ == "__main__":
    main()
