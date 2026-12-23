import sys
import asyncio

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from app.api.routes import health_router, project_router, scrape_router
from app.api.analytics import analytics_router, intelligence_router
from app.api.discovery import discovery_router
from app.api.generation import generation_router
from app.api.auth import auth_router
from app.core.logging import setup_logging
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import settings
from app.core.errors import DomainError
from app.providers.ai.gemini import GeminiAPIError, GeminiConfigurationError, GeminiResponseError
from app.providers.places import GooglePlacesAPIError
import logging

setup_logging()
logger = logging.getLogger("app.main")

app = FastAPI(title="Google Maps Competitor Update Intelligence API")

# Setup CORS with explicit production & dev origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
    max_age=600,
)

@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError):
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

# Failures of an outside service are not failures of this API, and the user should see which it was.
@app.exception_handler(GeminiConfigurationError)
async def ai_not_configured_handler(request: Request, exc: Exception):
    logger.error(f"AI provider is not configured: {exc}")
    return JSONResponse(status_code=503, content={"detail": str(exc)})

@app.exception_handler(GeminiAPIError)
@app.exception_handler(GeminiResponseError)
@app.exception_handler(GooglePlacesAPIError)
async def upstream_error_handler(request: Request, exc: Exception):
    logger.warning(f"Upstream error on {request.method} {request.url.path}: {exc}")
    return JSONResponse(status_code=502, content={"detail": str(exc)})

# Global unhandled exception handler to guarantee CORS headers on 500 responses
@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception(f"Unhandled error on {request.method} {request.url.path}: {exc}")
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal server error occurred"},
    )

app.include_router(health_router)
app.include_router(auth_router)
app.include_router(project_router)
app.include_router(scrape_router)
app.include_router(analytics_router)
app.include_router(intelligence_router)
app.include_router(discovery_router)
app.include_router(generation_router)

@app.on_event("startup")
async def on_startup():
    logger.info("Application starting up: recovering pending outbox dispatches...")
    try:
        from app.services.outbox_service import OutboxDispatcher
        from app.core.database import SessionLocal
        db = SessionLocal()
        try:
            dispatcher = OutboxDispatcher()
            recovered = await dispatcher.dispatch_pending(db, limit=50)
            if recovered > 0:
                logger.info(f"Startup outbox recovery: dispatched {recovered} pending messages.")

            # Reconcile genuinely stale generation jobs on startup (using safe execution & dispatch checks)
            try:
                from app.services.generation_service import GenerationService
                reconciled = GenerationService.reconcile_stale_generations(db)
                if reconciled > 0:
                    logger.info(f"Startup generation recovery: reconciled {reconciled} stale generation jobs.")
            except Exception as ge:
                logger.warning(f"Startup generation recovery warning: {ge}")
        finally:
            db.close()
    except Exception as e:
        logger.warning(f"Startup outbox recovery warning: {e}")

# Serve built frontend assets in production / single-service deployments
import os
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

frontend_dist = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "frontend", "dist")
if os.path.exists(frontend_dist):
    assets_dir = os.path.join(frontend_dist, "assets")
    if os.path.exists(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        # Don't hijack API or docs routes
        if full_path.startswith(("api", "docs", "redoc", "openapi.json", "health")):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        target_file = os.path.realpath(os.path.join(frontend_dist, full_path))
        # A path such as ../../backend/.env must not leave the frontend folder.
        inside = target_file.startswith(os.path.realpath(frontend_dist) + os.sep)
        if inside and os.path.isfile(target_file):
            return FileResponse(target_file)
        index_file = os.path.join(frontend_dist, "index.html")
        if os.path.exists(index_file):
            return FileResponse(index_file)
        return {"status": "running"}
else:
    @app.get("/")
    async def root():
        return {
            "name": "Google Maps Competitor Intelligence API",
            "status": "running",
            "docs": "/docs",
            "health": "/health"
        }
