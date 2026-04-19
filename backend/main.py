from __future__ import annotations

import logging

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from auth import AuthUser, get_current_user
from config import get_settings
from db import close_pool, init_pool
from routers.admin import router as admin_router
from routers.context import router as context_router
from routers.ws import router as ws_router
from services.session_store import get_latest_context, init_db

logging.basicConfig(level=logging.INFO)

settings = get_settings()
app = FastAPI(title="MUN AI Session Assistant")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ws_router)
app.include_router(admin_router)
app.include_router(context_router)


@app.on_event("startup")
async def on_startup() -> None:
    await init_pool()
    await init_db()


@app.on_event("shutdown")
async def on_shutdown() -> None:
    await close_pool()


@app.get("/healthz", include_in_schema=False)
async def healthcheck() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.get("/app-config", include_in_schema=False)
async def app_config(_: AuthUser = Depends(get_current_user)) -> JSONResponse:
    context = await get_latest_context()
    return JSONResponse(
        {
            "chunk_duration_ms": settings.chunk_duration_ms,
            "analysis_interval_seconds": settings.analysis_interval_seconds,
            "session_context": context,
        }
    )
