# AciseColabora — collaborative document workspace

AciseColabora is a portfolio prototype for collaborative document work in AciseAprende. It helps teams collaborate on plain-text documents without losing ownership or silently overwriting concurrent edits. Users can own workspaces, join others, receive `read`/`edit`/`admin` access per document, preview unsaved drafts over WebSockets, and review explicit revision conflicts. Save persists an immutable content version and audit event.

The stack is FastAPI, SQLAlchemy, Alembic and PostgreSQL behind a React/TypeScript frontend. Workspace ownership and active membership scope access; `expected_revision` protects saved edits, while an in-memory WebSocket hub handles presence and ephemeral drafts. Use `docker compose up --build` for local startup and the commands under [Verification](#verification) for tests. The hub requires one backend worker; the editor has no automatic character-level merge. The `fase-1` and `fase-2` branches preserve development stages.

## Requirements and architecture

Docker with Compose is required for the documented startup command. The stack uses Python 3.12 in Docker, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL, React, TypeScript, Vite and Tailwind CSS. [ARCHITECTURE.md](ARCHITECTURE.md) explains authorization, the live event flow and trade-offs; the ER diagram is available as [SVG](docs/ER.svg) and [Mermaid source](docs/ER.md); [DEVELOPMENT.md](DEVELOPMENT.md) records development decisions and validation. `.env.example` contains development-only examples; use a private, untracked `.env` with independent secrets for deployment.

## Local startup

Requires Docker with Compose. From this directory, run:

```sh
docker compose up --build
```

Open the frontend at <http://localhost:5173> and Swagger at <http://localhost:8000/docs>. The API health endpoint is <http://localhost:8000/health>. PostgreSQL is reachable only inside the Compose network. Compose uses local development defaults; copy `.env.example` to `.env` only to change them.

The local Compose stack runs `alembic upgrade head` in a one-shot migration service before the backend starts. Stop the stack with `docker compose down`; this preserves the named database volume. View logs with `docker compose logs -f`.

## Reproducible local demonstration

These are **fictional example credentials for a disposable local database only**. No user is preloaded and no demo account is created by a normal deployment. The example accounts are created only when someone registers them in the isolated local demo; never use these passwords in a shared or production environment.

| Account to register locally | Registration profile | Example password |
| --- | --- | --- |
| `demo.owner@example.com` | Manager | `AciseColaboraLocalDemo-Owner-2026!` |
| `demo.editor@example.com` | Collaborator | `AciseColaboraLocalDemo-Editor-2026!` |

From a fresh clone, start an isolated Compose project with `docker compose -p acisecolabora-demo up --build`. Its PostgreSQL volume is separate from the default `acisecolabora` project; the migration service initializes an empty database. Open <http://localhost:5173> in a normal browser window and an incognito window. Register the owner in the first window and the editor in the second using the table above. Each window keeps its own token in `sessionStorage`. If local ports 5173 or 8000 are already occupied, stop the conflicting local service or set `FRONTEND_PORT` and `BACKEND_PORT` for this demo project before starting it.

1. As the owner, create a workspace and a text document. Open **Manage members**, invite `demo.editor@example.com`, and note the workspace ID from the URL.
2. As the editor, open **Inbox** and accept the invitation. The workspace appears, but its document stays inaccessible until the owner grants a role.
3. As the owner, open the document's **Share document** section and grant the editor `edit`. In both windows, open that document. Type in one editor without pressing Save: the other window shows an unsaved live preview and both show connected-user presence. Save; the other window receives the committed revision without a reload.
4. Edit in both windows before one user saves. The other user's local text stays in place and the conflict controls appear. Resolve the conflict explicitly, save another revision, and use **Version history** to view, compare and restore versions. The restore creates a new version.
5. As the owner, inspect audit events at <http://localhost:8000/docs>: call `POST /auth/login` with the owner's example credentials, copy its `access_token` into Swagger's **Authorize** control, then call `GET /workspaces/{workspace_id}/audit`. Optionally change the editor's grant to `read` in **Share document** and reload their document: they can receive updates but cannot save or publish drafts.

Stop this isolated demo with `docker compose -p acisecolabora-demo down`; this keeps its named database volume. To repeat with a new empty database without deleting anything, choose a new project name such as `acisecolabora-demo-2`. The accounts above are created through the UI, not embedded in application code.

## Accounts and workspaces

Register at `/register` and select a manager or collaborator profile, then sign in. The profile is retained for compatibility; **it does not determine effective workspace access**. Any authenticated account can create a workspace and becomes its owner. The same account can accept an invitation to another owner's workspace without gaining management rights there. In **Manage members**, an owner searches registered users by email prefix (at least three characters, at most ten suggestions) or enters a full email, then sends an invitation. A pending invitation does not grant access. The invitee accepts or declines in **Inbox**; acceptance creates or reactivates membership. The owner can cancel pending invitations and remove active members other than themselves; removal immediately revokes workspace access and deletes that member's document grants in the workspace. A returning member needs new document grants. The original `POST /workspaces/{id}/users` endpoint still directly adds a registered user for existing clients and cancels their older pending invitations to that workspace. The dark sidebar lists authorized workspaces and accessible documents and collapses on narrow screens. Inbox shows in-app notifications with a read/unread count refreshed on navigation. The shared header shows the signed-in user, Sign out and breadcrumbs. No demo account is preloaded.

Alternatively, the owner can use **Create member account** in Manage members to create a new account and active membership immediately via `POST /workspaces/{id}/users/create`. For API compatibility this endpoint records the new account's profile as `collaborator`; that account can still create its own workspaces. The owner supplies an initial password of 12–128 characters and must communicate it privately; the API returns no password. An existing email returns 409, so existing users should be invited instead. Membership alone does not grant document access. Any signed-in user can use **Change password** (`POST /auth/change-password`) with their current and new passwords. Existing JWTs remain valid until their normal expiry after a password change, including tokens already held in other tabs; signing out clears only the current tab's token. There is no password reset, refresh token or session revocation mechanism.

The eight-hour JWT is stored per tab in `sessionStorage`. F5 keeps the session while the token remains valid. Sign out removes the token; a 401 indicating an invalid session requires signing in again. A 403 or 404 does not end the session. `sessionStorage` is accessible to JavaScript and does not protect against XSS.

Invitation endpoints: workspace owners use `GET/POST /workspaces/{id}/invitations` and `POST /workspaces/{id}/invitations/{invitation_id}/cancel`; invitees use `GET /inbox` and `POST /inbox/invitations/{invitation_id}/accept` or `/decline`. `GET /inbox/unread-count` and `POST /inbox/notifications/{notification_id}/read` are scoped to the signed-in user. Repeated answers, duplicate pending invitations and attempts to invite the owner return 409; unrelated users cannot read or answer an invitation.

## Documents and permissions

Open a workspace from the React list to create or view documents. The editor saves plain text explicitly. Every edit includes the revision last loaded; a stale revision returns HTTP 409 and must be reviewed against the latest server revision before retrying. A document always belongs to its original workspace. Delete is a soft delete, so the document disappears from normal reads while its audit record remains.

| Action | Workspace owner | Active member with read | edit | admin |
| --- | --- | --- | --- | --- |
| List/read granted documents | Yes, all | Yes | Yes | Yes |
| Receive live drafts and saved changes | Yes | Yes | Yes | Yes |
| Publish live drafts | Yes | No | Yes | Yes |
| Create document | Yes | No | No | No |
| Edit document | Yes | No | Yes | Yes |
| Manage document grants | Yes | No | No | Yes |
| Delete document | Yes | No | No | Yes |

An active workspace membership alone does not grant document access. Owners control only their own workspaces; other members need an explicit document grant regardless of registration profile. Grants can be managed through `GET`, `PUT /{user_id}`, `PUT /by-email` and `DELETE /{user_id}` under `/workspaces/{id}/documents/{document_id}/permissions`. The target must be an active member of that workspace and cannot be its owner, who already has implicit `admin` access. A document `admin` may manage that document's grants but cannot manage workspace membership, invitations or audit. The React **Share document** section allows a document admin to set a grant by email, change an existing role or revoke it. The backend enforces every check; hiding buttons in React is only a usability aid.

`POST /workspaces/{id}/documents` creates a document. `GET /workspaces/{id}/documents` lists visible documents. `GET`, `PATCH` and `DELETE /workspaces/{id}/documents/{document_id}` read, edit and delete a document. `PATCH` accepts `expected_revision` plus `title` or `content`. The API rejects attempts to set `workspace_id`, `created_by` or a role in document requests.

## Versions and audit

Creating a document stores version 1. Every successful edit, including a title-only edit, appends one version in the same transaction as the document update and audit row. `GET /workspaces/{id}/documents/{document_id}/versions` lists metadata; `GET .../versions/{version_id}` reads content; `GET .../diff?from=1&to=2` returns a plain-text unified diff. Anyone with `read`, `edit` or `admin` document access can list, read and compare versions. `POST .../restore/{version_id}` requires `edit` or `admin` and a body containing `expected_revision`; it appends a new version linked to the source version. The workspace owner has implicit `admin` access. Stale edits and restores return 409 without a version or audit row.

The migration snapshots the current content of every pre-existing document as version 1. Earlier edits cannot be reconstructed. For the snapshot author it uses the most recent `document.edit` audit actor when available, otherwise the document creator; this is best-effort attribution because earlier title-only edits were not distinguished. The snapshot is dated at migration time. `Document.revision` remains the concurrency token and may differ from `version_number` on migrated documents. Versions are append-only; no endpoint updates or deletes them. `GET /workspaces/{id}/audit` is restricted to the workspace owner and shows create, edit, restore, grant change and delete actions with actor, resource and timestamp.

## Verification

Run backend tests, frontend tests and the TypeScript/Vite build with:

```sh
docker compose run --rm backend python -m pytest -q
docker compose run --rm frontend sh -lc 'node --test tests/*.test.mjs'
docker compose run --rm frontend npm run build
```

The backend tests use isolated SQLite databases, including an upgrade with pre-existing members; check a deployment migration separately against PostgreSQL with `docker compose -f compose.phase2.yml run --rm --no-deps backend alembic current` when using the isolated Phase 2 stack. The API requires `JWT_SECRET` from the environment. Backend tests cover permissions, workspace isolation, invitations, WebSocket drafts and presence, conflicts, history, restore, audit and soft deletion. Frontend tests cover session handling, HTTP save outcomes and draft comparison logic; they are unit tests, so also validate the multiuser flow in a browser. Optionally check frontend dependencies with `docker compose run --rm frontend npm audit --audit-level=high`. Swagger is available at `/docs` locally and `/api/docs` behind the deployment proxy.

## Walkthrough and limitations

Register two accounts with either profile. One creates a workspace and invites the other by email. The invitee accepts in Inbox; only then does the workspace appear. The owner creates a document and grants read, edit or admin in **Share document**. The invitee can then use only those document permissions. The invitee can also create and administer a separate workspace while retaining the original grant. Save two revisions, compare them in **Version history**, and restore an earlier one; the restore creates a new version. Each owner can inspect the audit API only for their own workspace at `GET /workspaces/{id}/audit`.

Version history stores content, not historical titles. A title-only save still appends a content snapshot. Existing documents migrated from the earlier schema receive only a snapshot of their current content. Invitations and notifications are in-app only; there is no email, password reset, token refresh, per-user audit UI, rich text or bundled public HTTPS deployment. Keyboard and small-screen visual checks should be performed in a real browser for each deployment.

## Phase 2 live editing

Opening a document connects to `GET /workspaces/{workspace_id}/documents/{document_id}/live` as a WebSocket. The first message is `{ "type": "auth", "token": "..." }`; the token is sent in the WebSocket payload and never in a URL. The server validates the user and document grant before sending a `snapshot`. A `presence` event lists the connected users. The editor shows its connection state and connected users.

While an editor types, the client debounces WebSocket `draft` events by 200 ms. A draft carries the persisted `base_revision`, per-session `sequence`, title and content; the server supplies the authenticated author and session ID. Other sessions show a separate **unsaved** preview without changing their textarea. If they are also editing, a side-by-side comparison appears and both local drafts remain intact. `draft_clear` removes the preview when a draft is discarded, saved or its session ends. Reconnection receives current drafts in `snapshot` and resends a still-local draft when the saved revision permits it. Readers can view previews but cannot publish them. Draft messages do not write to PostgreSQL, history or audit.

Edits remain explicit: **Save** sends an HTTP `PATCH` with `title`, `content`, and `expected_revision`. The server applies a compare-and-swap revision check, commits a document version and audit row, returns the committed document, and sends `changed` to connected sessions. A stale save receives HTTP 409; the editor loads the latest revision and presents a conflict while preserving the local draft. A save request times out after 12 seconds. Since a timed-out write might have committed, the editor treats its result as uncertain, checks the latest revision, and never reports success without a confirmed response. Retrying the old revision cannot create a duplicate version; after reviewing a matching latest revision, Save is a no-op. This is whole-document conflict handling, not automatic merging or character-by-character coediting.

The backend checks document and workspace access on every HTTP save, before outgoing events, and periodically on idle WebSocket connections. Revocation closes a live connection. Reconnection receives a fresh snapshot and retains an unsaved draft for conflict review. WebSocket frames are limited to roughly 1.1 MB and content to one million characters. Live presence and immediate broadcasts use in-process memory: deploy **one backend worker**. The one-second access poll also detects REST updates and restores; end-to-end latency must be measured in the target environment rather than inferred from this design.

For validation evidence and the multiuser browser scenario, see [DEVELOPMENT.md](DEVELOPMENT.md). The event contract and a requirement-to-test map are in [ARCHITECTURE.md](ARCHITECTURE.md).

## Isolated deployment

`compose.phase2.yml` names its Compose project `acisecolabora-fase2` and defaults to port `8082`, producing a separate `acisecolabora-fase2_postgres_data` volume. Deploy it from a **separate directory** with its own untracked `.env` containing new `POSTGRES_PASSWORD` and `JWT_SECRET`. Inspect ports and Docker resources first. Use a dedicated directory and Compose project name for every deployment.

```sh
docker compose -f compose.phase2.yml up --wait -d db
docker compose -f compose.phase2.yml build backend frontend
docker compose -f compose.phase2.yml run --rm --no-deps backend alembic upgrade head
docker compose -f compose.phase2.yml up -d
docker compose -f compose.phase2.yml ps
curl -f http://localhost:8082/api/health
```

The WebSocket proxy uses `/api/workspaces/.../live`; only the frontend HTTP port is exposed. Preserve the named volume on restarts. If upgrading an existing Phase 2 database, verify its identity and back it up before migration.

The live smoke script can be run through the Compose network with `docker compose -f compose.phase2.yml run --rm --no-deps -v "$PWD/backend/smoke_live.py:/app/smoke_live.py:ro" backend python /app/smoke_live.py`. It creates fresh test accounts and a document in that database on every run; use only an isolated, disposable environment.

## AI-assisted development

The developer directed the work, selected the architecture, reviewed changes and retained responsibility for the result. Agents contributed implementation and tests during the real-time collaboration stage. [DEVELOPMENT.md](DEVELOPMENT.md) distinguishes documented contributions from unverified reviews, records rejected alternatives and failures, and links the work to commits and validation evidence.

## Optional self-hosted deployment

`compose.deploy.yml` serves the built frontend and proxies `/api` to FastAPI through one HTTP port. It requires an untracked, server-side `.env` containing `POSTGRES_PASSWORD` and `JWT_SECRET`; `HTTP_PORT` defaults to `8080`. Verify that the port and project name are free before starting. From the deployment directory, apply migrations as a controlled step, then start the stack:

```sh
docker compose -f compose.deploy.yml up --wait -d db
docker compose -f compose.deploy.yml build backend frontend
docker compose -f compose.deploy.yml run --rm --no-deps backend alembic upgrade head
docker compose -f compose.deploy.yml up -d
```

Check `docker compose -f compose.deploy.yml ps`, `curl -f http://localhost:8080/api/health`, the frontend at `http://localhost:8080/`, and Swagger at `http://localhost:8080/api/docs`. View logs with `docker compose -f compose.deploy.yml logs --tail=100`. For a redeploy, update the source and repeat the four commands. To roll back application code, restore the previous source revision and rebuild; do not roll back the database volume blindly after schema migrations. `docker compose -f compose.deploy.yml down` stops only this project and preserves its named database volume.
