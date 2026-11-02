import os

from fastapi import FastAPI

from app.auth import router as auth_router
from app.workspaces import router as workspaces_router

app = FastAPI(title="AciseColabora API", root_path=os.getenv("API_ROOT_PATH", ""))
app.include_router(auth_router)
app.include_router(workspaces_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
