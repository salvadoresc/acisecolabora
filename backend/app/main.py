import os

from fastapi import FastAPI

from app.auth import router as auth_router
from app.body_limit import BodySizeLimitMiddleware
from app.collaboration import router as collaboration_router
from app.documents import router as documents_router
from app.inbox import router as inbox_router
from app.workspaces import router as workspaces_router

app = FastAPI(title="AciseColabora API", root_path=os.getenv("API_ROOT_PATH", ""))
app.add_middleware(BodySizeLimitMiddleware)
app.include_router(auth_router)
app.include_router(workspaces_router)
app.include_router(documents_router)
app.include_router(collaboration_router)
app.include_router(inbox_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
