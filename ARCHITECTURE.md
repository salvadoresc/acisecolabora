# AciseColabora — architecture and decisions

## Purpose and scope
AciseColabora is a multi-workspace document app with registered manager/collaborator profiles, per-document read/edit/admin grants, immutable revisions, comparison, restoration and audit logs. Effective authority depends on workspace ownership, active membership and document grants, not the registration profile. Phase 2 adds WebSocket presence and unsaved draft previews while users type, with explicit conflict handling when a revision is persisted.

## Runtime architecture

The React/TypeScript frontend renders the workspace and document UI. In local development, Vite proxies `/api` HTTP and WebSocket traffic to FastAPI; in the isolated Fase 2 Compose deployment, Nginx serves the built frontend and proxies `/api` to FastAPI. FastAPI owns REST routes, the WebSocket room and authorization. SQLAlchemy/Alembic manage PostgreSQL data and migrations. The database is the source of truth for saved documents, versions and audit rows; active WebSocket connections and unsaved remote previews live in one backend process.

```mermaid
flowchart LR
    Browser[React editor] -->|HTTP /api| Proxy[Vite or Nginx]
    Browser <-->|WebSocket /api/.../live| Proxy
    Proxy -->|REST and WebSocket| API[FastAPI, one worker]
    API -->|SQLAlchemy| DB[(PostgreSQL)]
    API -->|presence and drafts| Hub[In-memory room]
```

## Technology choices
- **FastAPI** for typed REST endpoints and built-in OpenAPI at `/docs`.
- **SQLAlchemy 2 + Alembic** for relational models and repeatable migrations.
- **PostgreSQL** for constraints, foreign keys and transactions.
- **React + TypeScript + Vite**, React Router and a small `fetch` wrapper for HTTP requests.
- **Tailwind CSS and component-specific CSS** for the responsive UI; shadcn/ui is not installed.
- **Plain text editor (textarea)** with explicit Save; revisions and diffs operate on complete document text.
- **Docker Compose** for backend, frontend and database, with one-command startup.

## Domain model
- `users`: id, email (unique), password_hash, account_type (`manager`/`collaborator` registration profile retained for compatibility), created_at.
- `workspaces`: id, name, owner_id -> users.id, created_at.
- `workspace_members`: workspace_id, user_id, status, joined_at; unique(workspace_id,user_id).
- `documents`: id, workspace_id, title, current_content, created_by, revision, created_at, updated_at, deleted_at nullable (soft delete).
- `document_permissions`: document_id, user_id, role (`read`/`edit`/`admin`); unique(document_id,user_id).
- `document_versions`: id, document_id, version_number, content, author_id, created_at, source_version_id nullable; unique(document_id,version_number). Never update or delete versions.
- `audit_logs`: id, workspace_id, actor_id, action, resource_type, resource_id, created_at; document content and request bodies are not stored in audit rows.

## Phase 1 implementation notes

The implemented schema is shown in [the ER diagram](docs/ER.md). Audit rows record actor, action, resource and timestamp, without request bodies or document content; this avoids storing another copy of sensitive content. `documents.revision` is the optimistic concurrency token; `document_versions.version_number` is the history sequence. The values can differ for documents that predate the version migration. The migration stores one snapshot of each existing document's current content; it cannot recover earlier edits.

Users may register their own account for an invitation, or the workspace owner may create an account directly. The owner alone manages workspace membership. A document admin may set a document grant by email, but the API checks that the recipient is already an active member of the same workspace and is not its owner. Membership alone never exposes a document. The React client stores the eight-hour JWT per tab in `sessionStorage`, so F5 keeps the session while the token remains valid. Sign out removes the token; a 401 indicating an invalid session requires reauthentication, while 403 and 404 do not end the session. `sessionStorage` is accessible to JavaScript and does not protect against XSS. There is no refresh-token flow.

The owner may also create a new member account through `POST /workspaces/{id}/users/create`. Authorization runs before email lookup; this endpoint records the new account's profile as `collaborator`, which does not restrict ownership of other workspaces. The user, active membership and `member.add` audit event are committed together. Existing emails return 409. The owner supplies an initial password and must deliver it privately; only its Argon2 hash is stored. The existing invitation and direct-add endpoints retain their API contracts. Any authenticated user may change their own password through `POST /auth/change-password` after verifying the current password. Previously issued JWTs remain valid until expiry because tokens are not tied to password changes; there is no token revocation or password recovery flow.

The owner-only `GET /workspaces/{id}/users/search?email=` endpoint suggests registered users of either profile by a case-insensitive email prefix of at least three characters. It returns at most ten IDs and emails, excluding the owner and active members; it never exposes a general user directory. Document role changes continue to use the existing `PUT .../permissions/{user_id}` endpoint.

Workspace invitations and notifications are separate from documents and versions. The owner sends an invitation to any other registered user; a pending invitation grants no membership or document access. Only the invitee can accept or decline. Acceptance creates or reactivates the membership in the same transaction as changing invitation status and recording audit and notification rows. The owner may cancel a pending invitation. A partial unique index allows only one pending invitation per workspace and invitee, while preserving past declined/cancelled invitations. The existing `POST /workspaces/{id}/users` endpoint still directly adds a member for compatibility; the React member form now sends invitations. Inbox counts unread in-app notifications, refreshed on navigation, with no email or real-time delivery.

### Membership and roles
- An account's selected profile is fixed at registration and retained for existing records and API contracts. It is not an authorization role. No database migration or WebSocket protocol change is needed for mixed roles.
- Any authenticated account may create and own a workspace. Its owner has full control there, even without a `workspace_members` row. The same account may be an active member of another owner's workspace.
- The owner may invite or directly add an existing account of either profile, or create a new account with an active membership. The create-account endpoint still stores `collaborator` for compatibility.
- Membership alone does not grant document access. Any eligible active member may receive `read`, `edit` or `admin`, regardless of registration profile. The owner already has implicit document `admin` and cannot receive a redundant grant.
- A document `admin` can manage that document's grants but not workspace users, invitations or audit. Owning one workspace grants no authority over another.
- Any user with document access may list and compare versions; `edit` or `admin` is required to restore.

## Authorization strategy
1. Authenticate JWT and load user from database.
2. Resolve workspace, verify active membership or ownership.
3. Resolve document *within that workspace*; reject unrelated workspace IDs without disclosing existence (404 preferred).
4. For the workspace owner, allow document actions within their workspace. For other active members, resolve their explicit grant and compare required level.
5. Apply the same checks on versions, diff, restore, audit visibility and every mutation; never trust frontend visibility alone.
6. Restrict workspace user management and audit-log reading to its owner.

`require_document_access(db, user, workspace_id, document_id, min_role)` implements these checks for document REST and WebSocket operations; tests cover guessed IDs and revoked permissions.

### Mixed workspace roles decision

The original registration choice appeared to define a permanent manager or collaborator capability. During evaluation, the user reports that the project owner approved one account owning its own workspaces while collaborating in others. We kept `users.account_type` and the registration contract to preserve existing accounts and clients, and removed its use as an authorization gate. `workspaces.owner_id`, active `workspace_members` and per-document `document_permissions` already express the required scope. Consequently there is no schema migration, no change to existing grants and no change to WebSocket messages. The frontend now presents the registration choice as a profile and shows the effective role returned for each workspace.

Converting a global account type or adding a new workspace-role table would duplicate existing ownership and membership state and require data migration. Automatically granting all members document access would weaken isolation. The selected model keeps the existing contextual checks and preserves access already granted to existing users.

## REST API (selected routes)
- `POST /auth/register`, `POST /auth/login`, `GET /auth/me`, `POST /auth/change-password`.
- `POST /workspaces`, `GET /workspaces`, `GET /workspaces/{id}`.
- `GET /workspaces/{id}/users`, `POST /workspaces/{id}/users` (add existing), `POST /workspaces/{id}/users/create` (create account with collaborator profile); owner only.
- `GET /workspaces/{id}/documents`, `POST /workspaces/{id}/documents`.
- `GET /workspaces/{id}/documents/{doc_id}`, `PATCH .../{doc_id}`, `DELETE .../{doc_id}`.
- `GET .../{doc_id}/permissions`, `PUT .../{doc_id}/permissions/{user_id}`, `DELETE .../{doc_id}/permissions/{user_id}`.
- `GET .../{doc_id}/versions`, `GET .../{doc_id}/versions/{version_id}`.
- `GET .../{doc_id}/diff?from=1&to=2`, `POST .../{doc_id}/restore/{version_id}`.
- `GET /workspaces/{id}/audit` (owner only).

Every successful document save creates a new version in the same transaction as updating current content and writing audit metadata. `expected_revision` and a conditional SQL update prevent concurrent writes from silently overwriting one another.

## Frontend routes
- `/login`, `/register`, `/app`, `/app/inbox`, `/app/change-password`, `/app/workspaces/:id/documents/:docId`, `/app/workspaces/:id/users`.
- Document list and editor, explicit Save, sharing controls, version list and diff, restore confirmation, inbox and owner-only workspace user management.
- Unavailable actions are hidden or disabled based on API-reported effective permissions; the backend remains the source of truth.
- The sidebar collapses on mobile; the editor and conflict panels remain usable on narrow screens.

## Membership revocation in the mixed-roles branch

The final security review reproduced two pre-existing Phase 2 access paths: document grants survived membership removal and became effective again after re-entry; a pending invitation could survive direct addition and later reactivate a removed member. The corrected policy treats removal as revocation of all document grants in that workspace. `remove_member` deactivates membership, deletes those grants, cancels pending invitations and records the revocations in audit in one transaction. Documents, versions and earlier audit rows remain. A returning member must receive new document grants explicitly. Both reactivation paths also remove residual grants from memberships already inactive before this correction. Direct addition also cancels older pending invitations; an invitation can be accepted only while pending and while the user is not already active.

Membership, invitation and grant mutations lock the workspace row in PostgreSQL before changing state, so concurrent requests for the same workspace serialize. `set_permission` rechecks the acting document admin after acquiring the lock. WebSocket authorization checks close a removed member's active session; the room does not grant access independently of the database. These changes use existing invitation states and tables, without a migration.

## Phase 2 implementation

### Connection, authorization and presence

The browser opens `/api/workspaces/{workspace_id}/documents/{document_id}/live` and sends `{ "type": "auth", "token": "..." }` as its first bounded WebSocket message. Browser WebSocket APIs cannot set an Authorization header, so the token stays in the message rather than the URL. FastAPI decodes the JWT, loads the user, resolves the document **within the requested workspace** and checks at least `read` access before returning a `snapshot` with the saved document, connection `session_id`, active authorized drafts and connected users. A `presence` event updates the user list when peers join or leave. The room is keyed by workspace and document IDs. Identity and role fields sent by a client are rejected or ignored; the server derives actor ID, email and effective role from its own data.

The workspace owner has effective `admin` access. Any other active member needs an explicit document grant: `read` can receive snapshots, drafts and saved changes; `edit` can also publish drafts and save; `admin` can additionally manage grants and delete the document. Membership alone grants no document access. The server checks permission for incoming edit messages, outgoing data and once per second on idle connections. A revoked grant or membership closes access; downgrading a writer to `read` clears its published draft. Tests cover unauthorized document IDs, cross-workspace isolation and active-session revocation.

### Message flow and persistence boundary

| Direction | Event | Meaning |
| --- | --- | --- |
| Client → server | `auth` | Authenticate the socket before any document data is sent. |
| Server → client | `snapshot`, `presence` | Supply saved revision, authorized active drafts and current users; update the user list. |
| Client → server | `draft`, `draft_clear` | Publish or clear an unsaved preview. `draft` carries `base_revision`, per-session `sequence`, title and content. |
| Server → client | `draft_ack`, `draft`, `draft_clear` | Acknowledge an accepted draft, relay it with server-derived author/session identity, or remove a preview. An acknowledgement does not mean persistence. |
| Server → client | `changed` | Deliver a newly persisted document revision after an HTTP edit or restore. |
| Server → client | `error`, `access_lost` | Report malformed, forbidden or stale messages, or lost access. |

The backend also supports WebSocket `save` → `ack`/`conflict` for compatible clients and smoke tests. **The React editor uses HTTP `PATCH` for Save.** WebSocket `draft` messages are bounded to roughly 1.1 MB, require `edit` or `admin`, match the current persisted revision and have increasing sequence numbers. The client waits 200 ms after typing before sending. Drafts remain in the in-memory room, are scoped to one document, and do not create PostgreSQL versions or audit rows. They are cleared on disconnect, permission loss or a new persisted revision.

```mermaid
sequenceDiagram
    participant A as Editor A
    participant P as Vite / Nginx
    participant S as FastAPI room
    participant D as PostgreSQL
    participant B as Editor B
    A->>P: WS auth (JWT)
    P->>S: auth
    S-->>P: snapshot + presence
    P-->>A: snapshot + presence
    S-->>P: presence
    P-->>B: presence
    A->>P: draft after 200 ms (base_revision, sequence)
    P->>S: draft
    S-->>P: draft preview (unsaved)
    P-->>B: draft preview (unsaved)
    A->>P: HTTP PATCH (expected_revision)
    P->>S: PATCH
    S->>D: document + version + audit transaction
    D-->>S: committed revision or conflict
    S-->>P: HTTP 200 or 409
    P-->>A: HTTP 200 or 409
    S-->>P: changed (committed revision)
    P-->>B: changed (committed revision)
```

`save_revision` performs a conditional SQL update using `expected_revision`, then commits document content, an immutable version and an audit row together. A stale write returns HTTP 409 without a new version. The browser waits at most 12 seconds for an HTTP response, releases `saving` in `finally`, preserves its local text on error and labels a lost confirmation as uncertain. It checks the latest revision before retry; repeating a write based on an already advanced revision cannot create a duplicate version. Restore also creates a version and notifies the room.

### Local edits, conflicts and reconnection

The React editor stores saved document state separately from its local title/content. Incoming `draft` events render in an explicitly unsaved preview and never replace the textarea. When both users have local changes, each keeps its text and sees a side-by-side comparison. A committed `changed` revision replaces editor content only when no local edits are pending; otherwise the client preserves the local draft and shows the newer server revision with controls to load it or keep the draft for review on the new base. This is whole-document conflict handling, not automatic merging.

On a recoverable socket loss, the client reconnects with backoff and receives a fresh `snapshot`; an access-revocation close does not retry. It preserves an unsaved local draft, compares the new saved revision, and resends the draft only when based on the current revision. The server's one-second idle check also detects saved changes missed by a broadcast. Active remote previews are process-local and disappear when the backend restarts. The deployment therefore uses one Uvicorn worker; horizontal scaling needs a shared event bus and distributed presence. There is no CRDT, operational transformation, shared cursor or automatic character-level merge. See the development notes for observed validation and measurement limits.

### Traceability of the six original collaboration requirements

| Requirement | Implementation | Evidence | Limit |
| --- | --- | --- | --- |
| 1. Bidirectional real-time channel | Authenticated document WebSocket with `draft`, presence and committed-change events. | Automated: `test_collaboration.py`, `test_live_drafts.py`; smoke: proxy WebSocket through Nginx. | Hub is in one backend process. |
| 2. Connected-user indicator | `snapshot`/`presence` provide users; React displays connection state and count. | Automated: two-user presence test; manual: two browser tabs displayed `2 connected`. | Presence is not shared between workers. |
| 3. Changes visible within one second in normal conditions | 200 ms typing debounce and immediate `draft` relay before Save. | Automated: local TestClient assertion under one second; smoke: 0.015 s relay within VM Compose network; manual: second tab displayed preview without Save. | No instrumented end-to-end latency guarantee from external browsers; the smoke timing excludes debounce and LAN transit. |
| 4. Simultaneous edits without silent loss | Remote previews stay separate; comparison appears; Save uses `expected_revision` and explicit conflict controls. | Automated: concurrent-draft, save-conflict and frontend classification tests; manual: both drafts retained, later Save created conflict. | No automatic character-level merge. |
| 5. Versioning and audit retained | Drafts never persist; HTTP Save commits document, version and audit together. | Automated: no-version-before-Save and history/audit assertions; smoke: same boundary through proxy; manual: revision 4 after Save. | Versions store content snapshots, not historical titles. |
| 6. `read` receives but cannot emit changes | Server enforces `edit` for `draft` and saves; `read` receives authorized room events. | Automated: reader receives draft and is forbidden to send; manual: read-only editor received preview, with Save absent. | A hidden UI control alone is not a security boundary; backend performs the check. |

## Verification

Backend pytest covers workspace isolation, permissions, live collaboration, versions, restore and audit. Frontend Node tests cover session state, HTTP save outcomes and draft comparison. The frontend build runs TypeScript and Vite. The smoke script exercises the deployed proxy and database; separate manual browser checks verify the real editor. Commands are in [README.md](README.md), and recorded results and limitations are in the development notes. The schema is shown in [docs/ER.md](docs/ER.md).

## Intentional trade-offs
The implementation has no microservices, Redis, background queues, Redux, rich text or public deployment. The single-process WebSocket hub keeps the current deployment simple, with the scaling limit stated above.

## Deployment layout

The local `docker-compose.yml` runs Vite, FastAPI, PostgreSQL and a one-shot migration service. The isolated `compose.phase2.yml` runs the built frontend behind Nginx, one FastAPI worker and PostgreSQL on the developer's Ubuntu VM; only port `8082` is exposed, with a separate Compose project, database volume and untracked server-side `.env`. `compose.deploy.yml` remains an optional generic LAN deployment file. The private LAN address is not a public endpoint. See [README.md](README.md) for commands and the development notes for observed deployment checks.

## Repository and phase lifecycle
The repository uses ONE GitHub repository. `fase-1` is the complete, tested baseline and becomes immutable once Phase 2 begins. `fase-2` branches from the final `fase-1` commit and adds real-time collaboration. Both branches contain the same top-level `backend/`, `frontend/`, `docs/` and Compose layout. Git tracks differences; do not create directories named `fase-1/` or `fase-2/`.

A remote deployment is a running copy of one chosen revision, not an additional Git repository. Prefer deploying `fase-2` for the final demo. If changing deployed revisions, consider schema migrations and persistent data compatibility; do not blindly roll back the database.
