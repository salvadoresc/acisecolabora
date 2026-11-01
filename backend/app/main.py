import os

from fastapi import FastAPI

app = FastAPI(title="AciseColabora API", root_path=os.getenv("API_ROOT_PATH", ""))


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
