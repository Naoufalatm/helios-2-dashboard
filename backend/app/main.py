from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.api import api_router
from app.core.config import settings
from app.core.runtime_preflight import build_runtime_preflight_report, format_runtime_preflight

logger = logging.getLogger(__name__)

app = FastAPI(
    title=settings.app_name,
    description="Backend for the Helios Data Hub EUMETSAT dashboard",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.api_base_path)


@app.on_event("startup")
def runtime_preflight() -> None:
    report = build_runtime_preflight_report()
    for line in format_runtime_preflight(report):
        if line.startswith("Error:"):
            logger.error(line)
        elif line.startswith("Warning:"):
            logger.warning(line)
        else:
            logger.info(line)
    if not report.ready:
        raise RuntimeError("Backend runtime preflight failed. See logged errors for details.")


@app.get("/")
def root():
    return {
        "name": settings.app_name,
        "docs": "/docs",
        "api_base_path": settings.api_base_path,
    }
