# AciseColabora

Phase 1, Block 2 of the AciseColabora project. This checkpoint provides accounts, workspaces, plain-text documents and individual document grants. Version history, restoration and real-time editing are not implemented yet.

## Local startup

Requires Docker with Compose. From this directory, run:

```sh
docker compose up --build
```

Open the frontend at <http://localhost:5173> and Swagger at <http://localhost:8000/docs>. The API health endpoint is <http://localhost:8000/health>. PostgreSQL is reachable only inside the Compose network. Compose uses local development defaults; copy `.env.example` to `.env` only to change them.

The local Compose stack runs `alembic upgrade head` in a one-shot migration service before the backend starts. Stop the stack with `docker compose down`; this preserves the named database volume. View logs with `docker compose logs -f`.

## Accounts and workspaces

Register at `/register` as a manager or collaborator, then sign in. Account type is fixed at registration. A manager can create workspaces; manager authority applies only to spaces they own. A collaborator registers separately and does not see a workspace until its owner adds their email using `POST /workspaces/{id}/users` in Swagger. Only the owner can list, add or remove workspace users. Removed memberships become inactive and lose access. Tokens expire after eight hours and remain in browser memory, so refreshing the page requires signing in again.

## Documents and permissions

Open a workspace from the React list to create or view documents. The editor saves plain text explicitly. Every edit includes the revision last loaded; a stale revision returns HTTP 409 and the user must reload before saving. A document always belongs to its original workspace. Delete is a soft delete, so the document disappears from normal reads while its audit record remains.

| Action | Workspace owner | Active collaborator with read | edit | admin |
| --- | --- | --- | --- | --- |
| List/read granted documents | Yes, all | Yes | Yes | Yes |
| Create document | Yes | No | No | No |
| Edit document | Yes | No | Yes | Yes |
| Manage document grants | Yes | No | No | Yes |
| Delete document | Yes | No | No | Yes |

An active workspace membership alone does not grant document access. Managers own only their own workspaces; collaborators need a document grant. Grants can be managed through `GET`, `PUT /{user_id}` and `DELETE /{user_id}` under `/workspaces/{id}/documents/{document_id}/permissions`. The target must be an active collaborator in the same workspace. The React editor shows editing and deletion actions according to the API-reported role; the backend enforces every check. Grant management in React is deferred to the later share dialog.

`POST /workspaces/{id}/documents` creates a document. `GET /workspaces/{id}/documents` lists visible documents. `GET`, `PATCH` and `DELETE /workspaces/{id}/documents/{document_id}` read, edit and delete a document. `PATCH` accepts `expected_revision` plus `title` or `content`. The API rejects attempts to set `workspace_id`, `created_by` or a role in document requests.

Run backend tests with `docker compose run --rm backend python -m pytest -q` after the local stack has started. The tests use an isolated SQLite database; the deployment migration is checked separately against PostgreSQL. The API requires `JWT_SECRET` from the environment. `.env.example` contains local-only values and must not be used as a production secret file. Audit rows record document create/edit/delete and grant changes; immutable content versions are planned for Block 3.

## Optional Ubuntu LAN deployment

`compose.deploy.yml` serves the built frontend and proxies `/api` to FastAPI through one HTTP port. It requires an untracked, server-side `.env` containing `POSTGRES_PASSWORD` and `JWT_SECRET`; `HTTP_PORT` defaults to `8080`. Verify that the port and project name are free before starting. From the deployment directory, apply migrations as a controlled step, then start the stack:

```sh
docker compose -f compose.deploy.yml up --wait -d db
docker compose -f compose.deploy.yml build backend frontend
docker compose -f compose.deploy.yml run --rm --no-deps backend alembic upgrade head
docker compose -f compose.deploy.yml up -d
```

Check `docker compose -f compose.deploy.yml ps`, `curl -f http://localhost:8080/api/health`, the frontend at `http://localhost:8080/`, and Swagger at `http://localhost:8080/api/docs`. View logs with `docker compose -f compose.deploy.yml logs --tail=100`. For a redeploy, update the source and repeat the four commands. To roll back application code, restore the previous source revision and rebuild; do not roll back the database volume blindly after schema migrations. `docker compose -f compose.deploy.yml down` stops only this project and preserves its named database volume.
