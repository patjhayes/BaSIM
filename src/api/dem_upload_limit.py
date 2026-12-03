"""Bound DEM request bodies before Starlette parses multipart uploads."""

from tempfile import TemporaryFile

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.soakhydro.hydraulics.dem_extractor import MAX_BYTES


MAX_DEM_REQUEST_BYTES = MAX_BYTES + 64 * 1024
REPLAY_CHUNK_BYTES = 64 * 1024
DEM_UPLOAD_PATHS = {
    "/api/basin/extract-dem",
    "/api/spatial/dem-overlay",
    "/api/spatial/dem-inspect",
    "/api/spatial/sample-profile",
}


class DemUploadLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (scope["type"] != "http" or scope["method"] != "POST"
                or scope["path"].rstrip("/") not in DEM_UPLOAD_PATHS):
            await self.app(scope, receive, send)
            return

        with TemporaryFile() as body:
            size = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                size += len(chunk)
                if size > MAX_DEM_REQUEST_BYTES:
                    response = JSONResponse(
                        {"detail": "DEM request exceeds the 5 MB file limit plus multipart overhead."},
                        status_code=413,
                    )
                    await response(scope, receive, send)
                    return
                await run_in_threadpool(body.write, chunk)
                if not message.get("more_body", False):
                    break
            await run_in_threadpool(body.seek, 0)
            remaining = size
            finished = False

            async def replay() -> Message:
                nonlocal remaining, finished
                if finished:
                    return await receive()
                chunk = await run_in_threadpool(body.read, min(REPLAY_CHUNK_BYTES, remaining))
                remaining -= len(chunk)
                finished = remaining == 0
                return {"type": "http.request", "body": chunk, "more_body": not finished}

            await self.app(scope, replay, send)
