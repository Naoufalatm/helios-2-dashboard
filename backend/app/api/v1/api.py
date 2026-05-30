from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.routes import catalog, cloud_mask_type, cth, downloads, health, products, sarah, seviri, strategy

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(catalog.router)
api_router.include_router(products.router)
api_router.include_router(downloads.router)
api_router.include_router(strategy.router)
api_router.include_router(seviri.router)
api_router.include_router(cloud_mask_type.router)
api_router.include_router(cth.router)
api_router.include_router(sarah.router)
