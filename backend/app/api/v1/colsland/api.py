"""Colsland API namespace."""

from fastapi import APIRouter

from app.api.v1.colsland.endpoints import assets, documents, projects

router = APIRouter()
router.include_router(projects.router, prefix="/projects", tags=["colsland-projects"])
router.include_router(assets.router, prefix="/projects", tags=["colsland-assets"])
router.include_router(documents.router, prefix="/projects", tags=["colsland-documents"])
