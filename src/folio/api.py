from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from folio.config import Settings
from folio.errors import ConversationBusy, NotFoundError
from folio.routers import conversations, documents, extractions, tasks, workspaces
from folio.routers import settings as provider_routes
from folio.services.runtime import Runtime

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _parse_host(header: str) -> tuple[str, int | None] | None:
    if not header or any(ch.isspace() or ord(ch) < 32 for ch in header):
        return None
    try:
        parsed = urlsplit(f"http://{header}")
        if not parsed.hostname or parsed.path or parsed.username is not None:
            return None
        return parsed.hostname.lower(), parsed.port
    except ValueError:
        return None


def _normalize_allowed_hosts(hosts: tuple[str, ...]) -> set[str]:
    return {entry.strip().strip("[]").lower() for entry in hosts if entry.strip()}


def _same_origin(origin: str, request_scheme: str, host_name: str, host_port: int | None) -> bool:
    try:
        parsed = urlsplit(origin)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        origin_port = parsed.port or (80 if parsed.scheme == "http" else 443)
        expected_port = host_port or (80 if request_scheme == "http" else 443)
        return parsed.hostname.lower() == host_name and origin_port == expected_port
    except ValueError:
        return False


async def not_found(request: Request, exc: NotFoundError):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


async def invalid(request: Request, exc: ValueError):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


async def busy(request: Request, exc: ConversationBusy):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


async def invalid_request(request: Request, exc: RequestValidationError):
    # Validation input and context may contain credentials or uploaded document text.
    detail = [
        {key: error[key] for key in ("type", "loc", "msg") if key in error}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": detail})


def create_app(settings: Settings | None = None, model=None):
    resolved_settings = settings or Settings()
    allowed_hosts = _normalize_allowed_hosts(resolved_settings.allowed_hosts)
    runtime = Runtime(resolved_settings, model)
    app = FastAPI(title="Folio Document Agent", version="0.3.0", lifespan=runtime.lifespan)
    app.state.runtime = runtime

    @app.middleware("http")
    async def request_boundary_guard(request: Request, call_next):
        parsed_host = _parse_host(request.headers.get("host", ""))
        if "*" not in allowed_hosts:
            if parsed_host is None or parsed_host[0] not in allowed_hosts:
                return JSONResponse(status_code=403, content={"detail": "不允许的 Host 访问"})
        if request.method.upper() in _MUTATING_METHODS:
            fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
            if fetch_site and fetch_site not in {"same-origin", "none"}:
                return JSONResponse(status_code=403, content={"detail": "禁止跨站修改请求"})
            origin = request.headers.get("origin", "").strip()
            if origin:
                if parsed_host is None or not _same_origin(
                    origin, request.url.scheme, parsed_host[0], parsed_host[1]
                ):
                    return JSONResponse(status_code=403, content={"detail": "禁止跨站修改请求"})
        return await call_next(request)

    app.add_exception_handler(NotFoundError, not_found)
    app.add_exception_handler(ValueError, invalid)
    app.add_exception_handler(ConversationBusy, busy)
    app.add_exception_handler(RequestValidationError, invalid_request)
    for routes in (workspaces, provider_routes, conversations, documents, extractions, tasks):
        app.include_router(routes.router)

    frontend = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return app


app = create_app()
