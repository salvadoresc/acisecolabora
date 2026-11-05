# AciseColabora — architecture and decisions

## Purpose and scope
AciseColabora is a multi-workspace document app with manager/collaborator accounts, per-document read/edit/admin grants, immutable revisions, comparison, restoration and audit logs. Phase 2 adds real-time editing with presence and explicit conflict handling. Optimize for clarity, correctness and a focused development project.

## Technology choices
- **FastAPI** for typed REST endpoints and built-in OpenAPI at `/docs`.
- **SQLAlchemy 2 + Alembic** for relational models and repeatable migrations.
- **PostgreSQL** for constraints, foreign keys and transactions.
- **React + TypeScript + Vite**, React Router, native fetch or a small HTTP wrapper. Avoid Redux unless justified.
- **Tailwind + selectively used shadcn/ui** for accessible, restrained responsive UI.
- **Plain text editor (textarea)** for Phase 1; straightforward diffs and revisions. Rich text is not required by the project.
- **Docker Compose** for backend, frontend and database, with one-command startup.

## Domain model (proposed)
- `users`: id, email (unique), password_hash, account_type (`manager`/`collaborator`), created_at.
- `workspaces`: id, name, owner_id -> users.id, created_at.
- `workspace_members`: workspace_id, user_id, status, joined_at; unique(workspace_id,user_id).
- `documents`: id, workspace_id, title, current_content, created_by, created_at, updated_at, deleted_at nullable (soft-delete if used).
- `document_permissions`: document_id, user_id, role (`read`/`edit`/`admin`); unique(document_id,user_id).
- `document_versions`: id, document_id, version_number, content, author_id, created_at, source_version_id nullable; unique(document_id,version_number). Never update or delete versions.
- `audit_logs`: id, workspace_id, actor_id, action, resource_type, resource_id, created_at, details_json (minimal metadata, no secrets).

## Phase 1 implementation notes

The implemented schema is shown in [the ER diagram](docs/ER.md). It follows the model above except that `audit_logs.details_json` is absent: audit rows record actor, action, resource and timestamp, without request bodies or document content. This avoids storing another copy of sensitive content. `documents.revision` is the optimistic concurrency token; `document_versions.version_number` is the history sequence. The values can differ for documents that predate the version migration. The migration stores one snapshot of each existing document's current content; it cannot recover earlier edits.

Collaborators may register their own account for an invitation, or the workspace owner may create their account directly. The owner alone manages workspace membership. A document admin may set a document grant by email, but the API checks that the recipient is already an active collaborator in the same workspace. Membership alone never exposes a document. The React client stores the eight-hour JWT per tab in `sessionStorage`, so F5 keeps the session while the token remains valid. Sign out removes the token; a 401 indicating an invalid session requires reauthentication, while 403 and 404 do not end the session. `sessionStorage` is accessible to JavaScript and does not protect against XSS. There is no refresh-token flow.

The owner may also create a new collaborator through `POST /workspaces/{id}/users/create`. Authorization runs before email lookup; the account type is fixed server-side. The user, active membership and `member.add` audit event are committed together. Existing emails return 409. The owner supplies an initial password and must deliver it privately; only its Argon2 hash is stored. The existing invitation and direct-add endpoints retain their behavior. Any authenticated user may change their own password through `POST /auth/change-password` after verifying the current password. Previously issued JWTs remain valid until expiry because tokens are not tied to password changes; there is no token revocation or password recovery flow.

The owner-only `GET /workspaces/{id}/users/search?email=` endpoint suggests registered collaborators by a case-insensitive email prefix of at least three characters. It returns at most ten IDs and emails, excluding active members; it never exposes a general user directory. Document role changes continue to use the existing `PUT .../permissions/{user_id}` endpoint.

Workspace invitations and notifications are separate from documents and versions. The manager sends an invitation to a registered collaborator; a pending invitation grants no membership or document access. Only the invitee can accept or decline. Acceptance creates or reactivates the membership in the same transaction as changing invitation status and recording audit and notification rows. The manager may cancel a pending invitation. A partial unique index allows only one pending invitation per workspace and invitee, while preserving past declined/cancelled invitations. The existing `POST /workspaces/{id}/users` endpoint still directly adds a member for compatibility; the React member form now sends invitations. Inbox counts unread in-app notifications, refreshed on navigation, with no email or real-time delivery.

### Membership and role assumptions
- An account's selected type is fixed at registration for this project; do not allow a user to self-upgrade through a protected endpoint.
- A manager may create a workspace, invite an existing collaborator, or create a new collaborator with active membership. These are separate flows.
- A collaborator may belong to a workspace only through authorized membership; membership alone does not grant document access.
- A manager has full document control in a workspace they manage. A collaborator with `admin` on a document can manage that document's grants, but not workspace users.
- If multiple workspaces per manager are supported, evaluate manager rights relative to the workspace, not account_type alone. For this MVP, the workspace owner is the managing authority.
- For version history, allow any user with document access to list and compare; require edit or admin to restore (document the precise policy).

## Authorization strategy
1. Authenticate JWT and load user from database.
2. Resolve workspace, verify active membership or ownership.
3. Resolve document *within that workspace*; reject unrelated workspace IDs without disclosing existence (404 preferred).
4. For managers/owners, allow document actions within their workspace. For collaborators, resolve their explicit grant and compare required level.
5. Apply the same checks on versions, diff, restore, audit visibility and every mutation; never trust frontend visibility alone.
6. Restrict workspace user management to its manager; audit-log reading to manager (document this policy).

Implement a small `require_document_access(db, user, workspace_id, document_id, min_role)` helper rather than repeating authorization logic in routers. Tests must cover guessed IDs and revoked permissions.

## REST API (suggested; refine consistently)
- `POST /auth/register`, `POST /auth/login`, `GET /auth/me`, `POST /auth/change-password`.
- `POST /workspaces`, `GET /workspaces`, `GET /workspaces/{id}`.
- `GET /workspaces/{id}/users`, `POST /workspaces/{id}/users` (add existing), `POST /workspaces/{id}/users/create` (create collaborator); manager only.
- `GET /workspaces/{id}/documents`, `POST /workspaces/{id}/documents`.
- `GET /workspaces/{id}/documents/{doc_id}`, `PATCH .../{doc_id}`, `DELETE .../{doc_id}`.
- `GET .../{doc_id}/permissions`, `PUT .../{doc_id}/permissions/{user_id}`, `DELETE .../{doc_id}/permissions/{user_id}`.
- `GET .../{doc_id}/versions`, `GET .../{doc_id}/versions/{version_id}`.
- `GET .../{doc_id}/diff?from=1&to=2`, `POST .../{doc_id}/restore/{version_id}`.
- `GET /workspaces/{id}/audit` (manager only).

Every document save creates a new version in the same transaction as updating current content and writing audit metadata. Version numbers are allocated transactionally; concurrent writes must not silently overwrite one another (optimistic version check recommended).

## Frontend routes
- `/login`, `/register`, `/app`, `/app/workspaces/:id/documents/:docId`, `/app/workspaces/:id/users`.
- Document list and editor, explicit Save, share dialog, version list and diff, restore confirmation, manager user management.
- Hide/disable unavailable actions based on API-reported effective permissions, but treat backend as source of truth.
- Responsive layout: sidebar collapses on mobile; editor remains usable on narrow screens.

## Phase 2 implementation

Ephemeral collaboration uses bounded WebSocket `draft` and `draft_clear` messages. The backend validates edit access and the persisted base revision before relaying, derives author identity from authentication, and sequences each connection's drafts. Each `snapshot` includes authorized active drafts for the current revision. The frontend debounces typing by 200 ms, keeps remote previews apart from local editor state, and offers a two-column comparison for simultaneous edits. Read access can receive drafts but cannot publish. Drafts never create versions or audit entries; only Save does that.

The editor remains a plain-text textarea with explicit Save. HTTP `PATCH` performs browser saves; a WebSocket room carries authenticated snapshots, presence and committed changes. Browser clients authenticate in the first bounded WebSocket message because the browser API cannot set an Authorization header. The token is kept out of the URL. The server derives user identity and role from the JWT and database; it ignores client claims about identity. It checks access on each save, before outgoing events and once per second on idle connections.

Each save supplies `expected_revision`. The existing SQL compare-and-swap rejects stale writes. `save_revision` commits content, an immutable version and audit row together. The writer receives the committed document in the HTTP response; peers receive the committed `changed` snapshot. HTTP 409 causes an explicit conflict with the latest state. A 12-second HTTP timeout releases the Save button but leaves the result uncertain; the editor preserves its draft and checks the latest revision. This is safe against silent concurrent overwrites, but it does not merge independent character edits. The draft can be reapplied after review, so the user must consider whether the newer server content should be incorporated.

HTTP edits and restores notify the room, and a periodic revision check recovers changes missed during a disconnect or broadcast. A reconnection receives a fresh snapshot. Presence and immediate broadcasts are process-local, so the deployment supports one Uvicorn worker only. PostgreSQL remains the source of truth. Horizontal scaling would require a shared event bus and distributed presence. See `PROCESO-AGENTES.md` for measured results and limitations.

## Verification and delivery
- pytest cases for workspace isolation, all permission levels, saving versions, restoring append-only history and audit logging.
- API docs at `/docs`, migrations from empty DB, documented test command and example accounts.
- GitHub with meaningful commits and frozen `fase-1` branch, then `fase-2` based on it.
- Include a proper ER diagram (image/PDF), README, architecture document and agent-process document. Demo video is optional but valuable.

## Intentional trade-offs
No microservices, Redis, background queues, Redux, rich text or public deployment unless a proven requirement forces one. Favor a reliable plain-text editor and complete security flows over visual polish.

## Ubuntu demo deployment (added scope)
- Target is a pre-existing Ubuntu Docker host reachable via `ssh dockeradmin@ACISECOLABORA_HOST` on the developer's LAN. Its address is private; outside reviewers cannot access it directly.
- Keep the one-command local Compose workflow. Add an optional `compose.deploy.yml` or documented production Compose profile rather than making the local development setup depend on SSH.
- Prefer a single externally exposed HTTP port, proposed `8080` if available, with a lightweight reverse proxy routing `/` to the built React frontend and `/api` to FastAPI. Avoid exposing PostgreSQL or the backend's internal port directly. If `/api` is stripped by proxy, test Swagger/OpenAPI paths carefully.
- Store database state in a named Docker volume and keep credentials in an untracked server-side `.env`. Apply migrations in a documented controlled step. Provide `/health` and an application smoke test.
- For an internet-accessible demo, choose a domain or managed HTTPS tunnel only after explicit approval and review of authentication, demo data and network access. Do not assume the private LAN IP is reachable publicly.
- Do not make remote deployment a prerequisite for passing Phase 1; keep it as an independent demo step to avoid risking the required functionality.

## Repository and phase lifecycle
The repository uses ONE GitHub repository. `fase-1` is the complete, tested baseline and becomes immutable once Phase 2 begins. `fase-2` branches from the final `fase-1` commit and adds real-time collaboration. Both branches contain the same top-level `backend/`, `frontend/`, `docs/` and Compose layout. Git tracks differences; do not create directories named `fase-1/` or `fase-2/`.

A remote deployment is a running copy of one chosen revision, not an additional Git repository. Prefer deploying `fase-2` for the final demo. If changing deployed revisions, consider schema migrations and persistent data compatibility; do not blindly roll back the database.
