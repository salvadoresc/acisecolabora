"""Single-worker live document sessions backed by the existing revision CAS."""

import asyncio
import json
import secrets
from dataclasses import dataclass
from typing import Literal

import jwt
from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.authorization import require_document_access
from app.database import get_db
from app.models import DocumentVersion, User
from app.schemas import DocumentUpdate
from app.security import decode_access_token

router = APIRouter(tags=["collaboration"])
MAX_MESSAGE_BYTES = 1_100_000
MAX_AUTH_BYTES = 8_192
CHECK_INTERVAL = 1.0


class SaveMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["save"]
    request_id: str = Field(min_length=1, max_length=100)
    expected_revision: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    content: str | None = Field(default=None, max_length=1_000_000)


class DraftMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["draft"]
    base_revision: int = Field(ge=1)
    sequence: int = Field(ge=0, le=2_147_483_647)
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(max_length=1_000_000)


class DraftClearMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["draft_clear"]


@dataclass(eq=False)
class Peer:
    socket: WebSocket
    workspace_id: int
    document_id: int
    user_id: int
    email: str
    token: str
    last_revision: int
    engine: Engine
    session_id: str
    draft: dict | None = None
    last_draft_sequence: int = -1


class Hub:
    def __init__(self) -> None:
        self.rooms: dict[tuple[int, int], set[Peer]] = {}
        self.loop: asyncio.AbstractEventLoop | None = None

    async def join(self, peer: Peer) -> None:
        self.loop = asyncio.get_running_loop()
        self.rooms.setdefault((peer.workspace_id, peer.document_id), set()).add(peer)
        await self.presence(peer.workspace_id, peer.document_id)

    async def leave(self, peer: Peer) -> None:
        await self.clear_draft(peer)
        key = (peer.workspace_id, peer.document_id)
        room = self.rooms.get(key)
        if room is not None:
            room.discard(peer)
            if not room:
                self.rooms.pop(key, None)
        await self.presence(*key)

    async def send(self, peer: Peer, payload: dict) -> bool:
        try:
            if not self.allowed(peer):
                raise ValueError("Access lost")
            await peer.socket.send_json(payload)
            return True
        except (HTTPException, jwt.InvalidTokenError, ValueError, KeyError, TypeError):
            try:
                await peer.socket.send_json({"type": "access_lost"})
                await peer.socket.close(code=1008)
            except RuntimeError:
                pass
            self.rooms.get((peer.workspace_id, peer.document_id), set()).discard(peer)
            return False
        except (WebSocketDisconnect, RuntimeError):
            self.rooms.get((peer.workspace_id, peer.document_id), set()).discard(peer)
            return False

    @staticmethod
    def allowed(peer: Peer, min_role: Literal["read", "edit"] = "read") -> bool:
        try:
            if decode_access_token(peer.token) != peer.user_id:
                return False
            with Session(peer.engine) as db:
                user = db.get(User, peer.user_id)
                if user is None:
                    return False
                require_document_access(db, user, peer.workspace_id, peer.document_id, min_role)
            return True
        except (HTTPException, jwt.InvalidTokenError, ValueError, KeyError, TypeError):
            return False

    async def presence(self, workspace_id: int, document_id: int) -> None:
        room = self.rooms.get((workspace_id, document_id), set())
        active = []
        for peer in list(room):
            if self.allowed(peer):
                active.append(peer)
            else:
                await self.send(peer, {"type": "access_lost"})
        users = list({p.user_id: {"id": p.user_id, "email": p.email} for p in active}.values())
        for peer in active:
            await self.send(peer, {"type": "presence", "users": users})

    async def publish_draft(self, origin: Peer, draft: DraftMessage) -> None:
        payload = {
            "type": "draft", "document_id": origin.document_id,
            "actor_id": origin.user_id, "author_email": origin.email,
            "session_id": origin.session_id, "base_revision": draft.base_revision,
            "sequence": draft.sequence, "title": draft.title, "content": draft.content,
        }
        origin.draft = payload
        origin.last_draft_sequence = draft.sequence
        for peer in list(self.rooms.get((origin.workspace_id, origin.document_id), set())):
            if peer is not origin:
                await self.send(peer, payload)

    async def clear_draft(self, origin: Peer) -> None:
        if origin.draft is None:
            return
        origin.draft = None
        payload = {
            "type": "draft_clear", "document_id": origin.document_id,
            "actor_id": origin.user_id, "session_id": origin.session_id,
        }
        for peer in list(self.rooms.get((origin.workspace_id, origin.document_id), set())):
            if peer is not origin:
                await self.send(peer, payload)

    async def changed(self, workspace_id: int, document_id: int, actor_id: int, origin: Peer | None = None) -> None:
        from app.documents import document_response

        for peer in list(self.rooms.get((workspace_id, document_id), set())):
            if peer is origin:
                await self.clear_draft(peer)
                continue
            with Session(peer.engine) as db:
                user = db.get(User, peer.user_id)
                if user is None:
                    continue
                try:
                    document, role = require_document_access(db, user, workspace_id, document_id, "read")
                except HTTPException:
                    await self.send(peer, {"type": "access_lost"})
                    continue
                payload = document_response(document, role).model_dump(mode="json")
            if peer.draft is not None and peer.draft["base_revision"] != payload["revision"]:
                await self.clear_draft(peer)
            if await self.send(peer, {"type": "changed", "document": payload, "actor_id": actor_id}):
                peer.last_revision = payload["revision"]


hub = Hub()


def notify_document_changed(workspace_id: int, document_id: int, actor_id: int) -> None:
    """Schedule a broadcast after a committed REST edit or restore."""
    if hub.loop is not None and hub.loop.is_running():
        asyncio.run_coroutine_threadsafe(hub.changed(workspace_id, document_id, actor_id), hub.loop)


async def read_message(socket: WebSocket, limit: int) -> dict:
    raw = await socket.receive_text()
    if len(raw.encode("utf-8")) > limit:
        raise ValueError("Message too large")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Object required")
    return value


@router.websocket("/workspaces/{workspace_id}/documents/{document_id}/live")
async def document_live(socket: WebSocket, workspace_id: int, document_id: int, db_session: Session = Depends(get_db)) -> None:
    from app.documents import document_response, save_revision

    await socket.accept()
    session_engine = db_session.get_bind()
    peer: Peer | None = None
    try:
        auth = await asyncio.wait_for(read_message(socket, MAX_AUTH_BYTES), timeout=5)
        if set(auth) != {"type", "token"} or auth["type"] != "auth" or not isinstance(auth["token"], str):
            raise ValueError("Invalid authentication message")
        token = auth["token"]
        user_id = decode_access_token(token)
        with Session(session_engine) as db:
            user = db.get(User, user_id)
            if user is None:
                raise ValueError("Invalid identity")
            document, role = require_document_access(db, user, workspace_id, document_id, "read")
            snapshot = document_response(document, role).model_dump(mode="json")
            email = user.email
        peer = Peer(socket, workspace_id, document_id, user_id, email, token, snapshot["revision"], session_engine,
                    secrets.token_urlsafe(12))
        if not await hub.send(peer, {"type": "snapshot", "document": snapshot,
                                     "session_id": peer.session_id,
                                     "drafts": [p.draft for p in hub.rooms.get((workspace_id, document_id), set())
                                                if p.draft is not None
                                                and p.draft["base_revision"] == snapshot["revision"]
                                                and hub.allowed(p, "edit")],
                                     "presence": list({p.user_id: {"id": p.user_id, "email": p.email}
                                                       for p in hub.rooms.get((workspace_id, document_id), set())
                                                       if hub.allowed(p)}.values())}):
            return
        await hub.join(peer)
        while True:
            try:
                message = await asyncio.wait_for(read_message(socket, MAX_MESSAGE_BYTES), timeout=CHECK_INTERVAL)
            except asyncio.TimeoutError:
                try:
                    if decode_access_token(peer.token) != user_id:
                        break
                except (jwt.InvalidTokenError, ValueError, KeyError, TypeError):
                    await hub.send(peer, {"type": "access_lost"})
                    break
                with Session(session_engine) as db:
                    user = db.get(User, user_id)
                    if user is None:
                        break
                    try:
                        document, role = require_document_access(db, user, workspace_id, document_id, "read")
                    except HTTPException:
                        await hub.send(peer, {"type": "access_lost"})
                        break
                    if peer.draft is not None and (role == "read" or peer.draft["base_revision"] != document.revision):
                        await hub.clear_draft(peer)
                    if document.revision != peer.last_revision:
                        payload = document_response(document, role).model_dump(mode="json")
                        author = db.scalar(select(DocumentVersion.author_id).where(
                            DocumentVersion.document_id == document_id).order_by(DocumentVersion.version_number.desc()).limit(1))
                        if await hub.send(peer, {"type": "changed", "document": payload, "actor_id": author}):
                            peer.last_revision = document.revision
                continue
            if message.get("type") == "draft":
                try:
                    draft = DraftMessage.model_validate(message)
                except ValidationError:
                    await hub.send(peer, {"type": "error", "code": "invalid_message"})
                    continue
                with Session(session_engine) as db:
                    user = db.get(User, user_id)
                    if user is None:
                        break
                    try:
                        document, role = require_document_access(db, user, workspace_id, document_id, "edit")
                    except HTTPException as exc:
                        if exc.status_code == 403:
                            await hub.clear_draft(peer)
                            await hub.send(peer, {"type": "error", "code": "forbidden", "sequence": draft.sequence})
                            continue
                        await hub.send(peer, {"type": "access_lost"})
                        break
                    if draft.base_revision != document.revision:
                        await hub.clear_draft(peer)
                        await hub.send(peer, {"type": "error", "code": "stale_revision", "sequence": draft.sequence,
                                              "document": document_response(document, role).model_dump(mode="json")})
                        continue
                if draft.sequence <= peer.last_draft_sequence:
                    await hub.send(peer, {"type": "error", "code": "stale_sequence", "sequence": draft.sequence})
                    continue
                if not await hub.send(peer, {"type": "draft_ack", "sequence": draft.sequence}):
                    break
                await hub.publish_draft(peer, draft)
                continue
            if message.get("type") == "draft_clear":
                try:
                    DraftClearMessage.model_validate(message)
                except ValidationError:
                    await hub.send(peer, {"type": "error", "code": "invalid_message"})
                    continue
                with Session(session_engine) as db:
                    user = db.get(User, user_id)
                    if user is None:
                        break
                    try:
                        require_document_access(db, user, workspace_id, document_id, "edit")
                    except HTTPException as exc:
                        await hub.clear_draft(peer)
                        if exc.status_code == 403:
                            await hub.send(peer, {"type": "error", "code": "forbidden"})
                            continue
                        await hub.send(peer, {"type": "access_lost"})
                        break
                await hub.clear_draft(peer)
                continue
            try:
                save = SaveMessage.model_validate(message)
                update = DocumentUpdate(expected_revision=save.expected_revision, title=save.title, content=save.content)
            except ValidationError:
                await hub.send(peer, {"type": "error", "code": "invalid_message"})
                continue
            with Session(session_engine) as db:
                user = db.get(User, user_id)
                if user is None:
                    break
                try:
                    document, role = require_document_access(db, user, workspace_id, document_id, "edit")
                except HTTPException as exc:
                    if exc.status_code == 403:
                        await hub.send(peer, {"type": "error", "code": "forbidden", "request_id": save.request_id})
                        continue
                    await hub.send(peer, {"type": "access_lost"})
                    break
                changes = {}
                if update.title is not None:
                    changes["title"] = update.title.strip()
                    if not changes["title"]:
                        await hub.send(peer, {"type": "error", "code": "invalid_message", "request_id": save.request_id})
                        continue
                if update.content is not None:
                    changes["current_content"] = update.content
                try:
                    save_revision(db, document, user, save.expected_revision, changes, "document.edit")
                except HTTPException as exc:
                    if exc.status_code != 409:
                        raise
                    db.rollback()
                    fresh, fresh_role = require_document_access(db, user, workspace_id, document_id, "read")
                    await hub.send(peer, {"type": "conflict", "request_id": save.request_id,
                                          "document": document_response(fresh, fresh_role).model_dump(mode="json")})
                    continue
                payload = document_response(document, role).model_dump(mode="json")
            peer.last_revision = payload["revision"]
            await hub.send(peer, {"type": "ack", "request_id": save.request_id, "document": payload})
            await hub.changed(workspace_id, document_id, user_id, origin=peer)
    except (WebSocketDisconnect, asyncio.TimeoutError):
        pass
    except (ValueError, KeyError, TypeError, json.JSONDecodeError, jwt.InvalidTokenError, HTTPException):
        try:
            await socket.close(code=1008)
        except RuntimeError:
            pass
    finally:
        if peer is not None:
            await hub.leave(peer)
