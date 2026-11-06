"""Bound HTTP request bodies before FastAPI parses JSON."""

import re
from collections import deque

from starlette.responses import JSONResponse


STANDARD_BODY_BYTES = 64 * 1024
# JSON can encode one non-BMP character as a 12-byte surrogate-pair escape.
# Leave space for the document title and other JSON fields around 1M characters.
DOCUMENT_BODY_BYTES = 12_100_000
DOCUMENT_PATH = re.compile(r"/workspaces/\d+/documents(?:/\d+)?")


class BodySizeLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = (
            DOCUMENT_BODY_BYTES
            if scope["method"] in {"POST", "PATCH"} and DOCUMENT_PATH.fullmatch(scope["path"])
            else STANDARD_BODY_BYTES
        )
        headers = dict(scope["headers"])
        declared = headers.get(b"content-length")
        if declared is not None:
            try:
                length = int(declared)
            except ValueError:
                length = -1
            if length < 0:
                await JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)(scope, receive, send)
                return
            if length > limit:
                await JSONResponse({"detail": "Request body too large"}, status_code=413)(scope, receive, send)
                return

        received = 0
        buffered = deque()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            buffered.append(message)
            received += len(message.get("body", b""))
            if received > limit:
                await JSONResponse({"detail": "Request body too large"}, status_code=413)(scope, receive, send)
                return
            if not message.get("more_body", False):
                break

        async def replay_receive():
            if buffered:
                return buffered.popleft()
            return await receive()

        await self.app(scope, replay_receive, send)
