"""The "print your photo" web page and its job API.

Needs the optional web dependencies: pip install -e ".[web]"

    GET  /                  the page (index.html and its files)
    GET  /api/info          charset and limits, so the page matches the station
    POST /api/jobs          {"code": "K7HX", "text": "..."}: queue art for a waiting code
    GET  /api/jobs?code=K7HX  state of a code: waiting, printing, done, stopped, ...
                            (also /api/jobs/{code})
    POST /api/stop          {"code": "K7HX"}: cancel the wait or stop the printout

Only text is accepted. Images are converted in the visitor's browser and never
reach the server; nothing is written to disk.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from importlib import resources

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .jobs import CODE_ALPHABET, CODE_LENGTH, JobBoard, JobError
from .ratelimit import BAD_CODE, REQUEST, SEND, MemoryStore, RateLimiter
from .terminal import CHAR_TIME

log = logging.getLogger(__name__)

MAX_BODY = 64 * 1024  # bytes; 72 x 80 characters of art is under 6 KB
WEB_DIR = resources.files("ttystation") / "web"


async def _read_json(request: Request) -> dict:
    """Read a JSON body, refusing anything over MAX_BODY without reading it all."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY:
        raise JobError(413, "Request too large.")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise JobError(413, "Request too large.")
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise JobError(400, "Request body must be JSON.") from None
    if not isinstance(data, dict):
        raise JobError(400, "Request body must be a JSON object.")
    return data


def create_app(board: JobBoard, limiter: RateLimiter | None = None) -> FastAPI:
    app = FastAPI(title="Teletype Station", docs_url=None, redoc_url=None, openapi_url=None)
    # Same per-visitor limits as the hosted relay: on the Wi-Fi, anyone can reach this.
    limiter = limiter or RateLimiter(MemoryStore())

    def visitor(request: Request, send: bool = False) -> str:
        ip = request.client.host if request.client else "unknown"
        if limiter.hit("req", ip, REQUEST) or limiter.over("bad", ip, BAD_CODE):
            raise JobError(429, "Too many requests. Please wait a few minutes.")
        if send and limiter.hit("send", ip, SEND):
            raise JobError(429, "Too many pictures sent. Please wait a few minutes.")
        return ip

    def checked(ip: str, action):
        """Run a board call; a wrong code counts against the visitor."""
        try:
            return action()
        except JobError as exc:
            if exc.status == 404 and limiter.hit("bad", ip, BAD_CODE):
                raise JobError(429, "Too many wrong codes. Please wait a few minutes.") from None
            raise

    @app.exception_handler(JobError)
    async def job_error(request: Request, exc: JobError) -> JSONResponse:
        log.info("%s %s rejected (%s): %s", request.method, request.url.path, exc.status, exc.message)
        return JSONResponse({"error": exc.message}, status_code=exc.status)

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(str(WEB_DIR / "index.html"))

    @app.get("/api/info")
    async def info() -> dict:
        limits = board.limits
        return {
            "charset": "".join(sorted(limits.charset())),
            "max_cols": limits.max_cols,
            "max_lines": limits.max_lines,
            "max_seconds": limits.max_seconds,
            "variant": limits.variant,
            "cr_fill": limits.cr_fill,
            "chars_per_second": 1 / CHAR_TIME,
            "code_alphabet": CODE_ALPHABET,
            "code_length": CODE_LENGTH,
        }

    @app.post("/api/jobs")
    async def submit(request: Request) -> dict:
        ip = visitor(request, send=True)
        data = await _read_json(request)
        seconds = checked(ip, lambda: board.submit(data.get("code"), data.get("text")))
        log.info("job accepted for code %s, about %.0f s", data.get("code"), seconds)
        return {"status": "accepted", "seconds": round(seconds)}

    @app.get("/api/jobs")
    async def status_query(request: Request, code: str = "") -> dict:
        ip = visitor(request)
        return {"status": checked(ip, lambda: board.status(code))}

    @app.get("/api/jobs/{code}")
    async def status(request: Request, code: str) -> dict:
        ip = visitor(request)
        return {"status": checked(ip, lambda: board.status(code))}

    @app.post("/api/stop")
    async def stop(request: Request) -> dict:
        ip = visitor(request)
        data = await _read_json(request)
        state = checked(ip, lambda: board.stop(data.get("code")))
        log.warning("stop requested for code %s: %s", data.get("code"), state)
        return {"status": state}

    app.mount("/", StaticFiles(directory=str(WEB_DIR)), name="static")
    return app


def start_in_thread(board: JobBoard, host: str, port: int, timeout: float = 5.0):
    """Run the server in a daemon thread. Returns the uvicorn Server, or None
    if it did not start (port in use, for example)."""
    import uvicorn

    config = uvicorn.Config(create_app(board), host=host, port=port,
                            log_config=None, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="ttystation-web", daemon=True)
    thread.start()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and thread.is_alive() and not server.started:
        time.sleep(0.05)
    if not server.started:
        log.error("web server did not start on %s:%s", host, port)
        server.should_exit = True
        return None
    log.info("web server on %s:%s", host, port)
    return server
