"""Application factory and Uvicorn entry point: python -m coordinator.main"""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from . import artifacts, leases, reports, routes, telemetry
from .config import Settings, load_settings
from .db import DEFAULT_DB_PATH, Database

SWEEP_SECONDS = 5


def _sweep(db: Database, runs_root: Path) -> None:
    with db.transaction() as conn:
        leases.expire_stale(conn)
    reports.flush(db, runs_root)  # Also retries reports that failed to write.


async def _sweep_loop(db: Database, runs_root: Path) -> None:
    # Requeues tasks from disconnected workers even when no requests arrive.
    while True:
        try:
            await asyncio.to_thread(_sweep, db, runs_root)
        except Exception:
            logging.getLogger(__name__).exception("lease sweep failed")
        await asyncio.sleep(SWEEP_SECONDS)


def create_app(settings: Settings | None = None, db_path: Path = DEFAULT_DB_PATH,
               runs_root: Path = artifacts.DEFAULT_RUNS_ROOT) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sweeper = asyncio.create_task(_sweep_loop(app.state.db, app.state.runs_root))
        yield
        sweeper.cancel()

    app = FastAPI(title="Coordinator", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = Database(db_path)
    app.state.runs_root = Path(runs_root)
    app.add_middleware(reports.ReportMiddleware)
    app.include_router(routes.router)
    app.include_router(telemetry.router)

    @app.exception_handler(leases.LeaseError)
    async def conflict(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(leases.NotFound)
    async def not_found(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(artifacts.UnsafePath)
    async def unsafe_path(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(artifacts.TooLarge)
    async def too_large(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=413)

    return app


def main() -> None:
    settings = load_settings()
    # Open SSE streams never finish on their own, so cap the shutdown wait.
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port,
                timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
