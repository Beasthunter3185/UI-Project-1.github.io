"""Application factory and Uvicorn entry point: python -m coordinator.main"""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import (artifacts, assistant, leases, limits, live, model_catalog, model_check, provider_runner, providers, reassign, reports,
               routes, runtime_keys, schematic_planner, stream, telemetry, voice_relay)
from .config import Settings, load_settings
from .db import DEFAULT_DB_PATH, Database

SWEEP_SECONDS = 5


def _sweep(db: Database, runs_root: Path, limiter: limits.ProviderLimits) -> None:
    with db.transaction() as conn:
        leases.expire_stale(conn)
        limiter.day.flush(conn)
        reassign.sweep(conn, limiter.cooling(conn))
    reports.flush(db, runs_root)  # Also retries reports that failed to write.


async def _sweep_loop(db: Database, runs_root: Path, limiter: limits.ProviderLimits) -> None:
    # Requeues tasks from disconnected workers even when no requests arrive.
    while True:
        try:
            await asyncio.to_thread(_sweep, db, runs_root, limiter)
        except Exception:
            logging.getLogger(__name__).exception("lease sweep failed")
        await asyncio.sleep(SWEEP_SECONDS)


def create_app(settings: Settings | None = None, db_path: Path = DEFAULT_DB_PATH,
               runs_root: Path = artifacts.DEFAULT_RUNS_ROOT) -> FastAPI:
    settings = settings or load_settings()
    runtime_keys.reset({"gemini": settings.gemini_api_key, "groq": settings.groq_api_key,
                        "openrouter": settings.openrouter_api_key})
    runtime_keys.install_log_redaction()
    limits.configure(settings.pool_planner_slots, settings.pool_contrarian_slots)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sweeper = asyncio.create_task(_sweep_loop(
            app.state.db, app.state.runs_root, app.state.limits))
        runner = asyncio.create_task(provider_runner.loop(app))
        planner = asyncio.create_task(schematic_planner.loop(app))
        helper = asyncio.create_task(assistant.loop(app))
        yield
        app.state.model_checks.cancel()
        planner.cancel()
        helper.cancel()
        runner.cancel()
        sweeper.cancel()
        app.state.broker.close()
        with app.state.db.transaction() as conn:
            app.state.limits.day.flush(conn)

    app = FastAPI(title="Coordinator", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = Database(db_path)
    app.state.limits = limits.ProviderLimits()
    app.state.assistant_waits = {}  # message_id: (until, since), while a cloud model is at its limit (assistant.py).
    with app.state.db.transaction() as conn:
        app.state.limits.day.load(conn)
        schematic_planner.fail_interrupted(conn)
        assistant.fail_interrupted(conn)
    app.state.runs_root = Path(runs_root)
    app.state.broker = stream.Broker(app.state.db)
    app.state.provider_transport = None  # Tests substitute a mock.
    app.state.model_cache = model_catalog.Cache()
    app.state.live = live.LiveRates()
    app.state.model_checks = model_check.Checks()
    app.state.voice = voice_relay.Relay()
    app.state.repo_folders = {}  # node_id: the repos it has, as of its last claim (desk.py).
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

    @app.exception_handler(providers.MasterKeyError)
    async def no_master_key(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=503)

    @app.exception_handler(providers.ProviderConflict)
    async def bad_provider(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        if not request.url.path.startswith(("/providers", "/config", "/schematics", "/assistant")):
            return await request_validation_exception_handler(request, exc)
        # The default reply quotes the input, which could echo an API key back.
        errors = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    return app


def main() -> None:
    settings = load_settings()
    # Open SSE streams never finish on their own, so cap the shutdown wait.
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port,
                timeout_graceful_shutdown=3, ws_max_size=64 * 1024)


if __name__ == "__main__":
    main()
