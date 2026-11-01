# AciseColabora

Phase 1 bootstrap for the AciseColabora project. This checkpoint provides FastAPI, React/TypeScript, and PostgreSQL. Document and account features are planned in the architecture plan and are not implemented yet.

## Local startup

Requires Docker with Compose. From this directory, run:

```sh
docker compose up --build
```

Open the frontend at <http://localhost:5173> and Swagger at <http://localhost:8000/docs>. The API health endpoint is <http://localhost:8000/health>. PostgreSQL is reachable only inside the Compose network. Compose uses local development defaults; copy `.env.example` to `.env` only to change them.

Stop the stack with `docker compose down`. This preserves the named database volume. View logs with `docker compose logs -f`. No database schema is created at startup; the initial Alembic migration belongs to Block 1.
