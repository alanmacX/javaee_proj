from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from folio.config import Settings
from folio.errors import ConversationBusy, NotFoundError
from folio.routers import conversations, documents, extractions, tasks, workspaces
from folio.routers import settings as provider_routes
from folio.services.runtime import Runtime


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
    runtime = Runtime(settings or Settings(), model)
    app = FastAPI(title="Folio Document Agent", version="0.3.0", lifespan=runtime.lifespan)
    app.state.runtime = runtime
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
