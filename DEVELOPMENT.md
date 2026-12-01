# AciseColabora: engineering notes

AciseColabora is a collaborative document workspace prototype for AciseAprende. This note records the technical decisions and validation that can be checked in the repository. The work was directed and reviewed by the developer with AI assistance during implementation and testing. Git records the developer's commits; it does not identify which tool wrote each line.

## Development stages

1. A FastAPI, React and PostgreSQL Compose scaffold established the local runtime.
2. Accounts, workspace membership and document grants established access boundaries.
3. Documents gained immutable content versions, diffs, restoration and audit events.
4. The frontend gained member management, sharing, navigation and responsive layouts.
5. WebSocket rooms added presence, live unsaved previews and revision notifications. Explicit HTTP saves retained the transactional version and audit boundary.
6. Contextual workspace roles and membership revocation closed authorization gaps.

The `fase-1` branch shows the baseline with documents and history. The `fase-2` branch adds live collaboration. `main` points to the current stage, and `feature/roles-mixtos` preserves the contextual role integration branch.

## Key decisions

- Workspace ownership, active membership and per-document grants determine access. The registration profile remains for compatibility but does not confer global authority.
- Every save includes `expected_revision`. A stale save returns HTTP 409 and leaves the local draft available for review.
- A successful save updates the document and appends a content version and audit event in one transaction. Restoring an older version appends another version.
- WebSocket draft messages are ephemeral. They show another editor's unsaved text without replacing the local textarea or writing a database version.
- A `read` grant permits viewing authorized updates but cannot publish drafts or save. Removing a member revokes their document grants and active access.
- Presence and drafts live in one backend process. More workers would need a shared event bus and distributed presence.

## Validation and limits

Backend tests cover authentication, workspace isolation, grants, invitations, revocation, concurrency, versions, restore, audit and WebSocket behavior. Frontend tests cover session state, save outcomes, draft comparison and content injection. The TypeScript/Vite build checks the frontend bundle. Run the commands in [README.md](README.md#verification).

On 2026-12-01, an isolated Docker Compose project passed **49 backend tests** and **19 frontend tests**, and its TypeScript/Vite production build completed. A separate Compose deployment used a new database volume and passed the live HTTP/WebSocket smoke test through Nginx: unsaved draft relay, two-user presence, conflict handling, HTTP save and broadcast, persistence, version history, and audit. The smoke script creates fictional accounts and a document in its target database, so run it only in an isolated demo environment.

The multiuser flow was also checked with two browser sessions: one editor's unsaved draft appeared as a separate preview, simultaneous local drafts remained intact, a save created a revision, and the other editor received a conflict to resolve. These observations do not establish a latency guarantee for remote browsers. The in-process draft hub loses remote previews on a backend restart; a connected client can resend its own pending draft after reconnecting when its base revision is still current. The editor does not merge characters automatically.

## Repository presentation

This is a portfolio prototype. The README's demo accounts are examples created through the UI in an isolated local database. A deployment requires private environment secrets and a dedicated Compose project. No production AciseAprende deployment or existing user base is implied by this repository.
