# AciseColabora

Phase 1 bootstrap for the AciseColabora project. This checkpoint provides FastAPI, React/TypeScript, and PostgreSQL. Document and account features are planned in the architecture plan and are not implemented yet.

## Local startup

Requires Docker with Compose. From this directory, run:

```sh
docker compose up --build
```

Open the frontend at <http://localhost:5173> and Swagger at <http://localhost:8000/docs>. The API health endpoint is <http://localhost:8000/health>. PostgreSQL is reachable only inside the Compose network. Compose uses local development defaults; copy `.env.example` to `.env` only to change them.

Stop the stack with `docker compose down`. This preserves the named database volume. View logs with `docker compose logs -f`. No database schema is created at startup; the initial Alembic migration belongs to Block 1.

## Optional Ubuntu LAN deployment

`compose.deploy.yml` serves the built frontend and proxies `/api` to FastAPI through one HTTP port. It requires an untracked, server-side `.env` containing `POSTGRES_PASSWORD`; `HTTP_PORT` defaults to `8080`. Verify that the port and project name are free before starting. From the deployment directory, run `docker compose -f compose.deploy.yml up --build -d`. Check `docker compose -f compose.deploy.yml ps`, `curl -f http://localhost:8080/api/health`, the frontend at `http://localhost:8080/`, and Swagger at `http://localhost:8080/api/docs`. View logs with `docker compose -f compose.deploy.yml logs --tail=100`. To redeploy after updating the source, rerun the startup command. To roll back application code, restore the previous source revision and rerun it; do not roll back the database volume blindly after schema migrations. `docker compose -f compose.deploy.yml down` stops only this project and preserves its named database volume.
