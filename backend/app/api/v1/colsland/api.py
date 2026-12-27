"""Colsland API namespace."""

from fastapi import APIRouter

from app.api.v1.colsland.endpoints import (
    assets,
    bot,
    collab,
    documents,
    history,
    projects,
    todos,
)

router = APIRouter()
router.include_router(projects.router, prefix="/projects", tags=["colsland-projects"])
router.include_router(assets.router, prefix="/projects", tags=["colsland-assets"])
router.include_router(documents.router, prefix="/projects", tags=["colsland-documents"])
router.include_router(history.router, prefix="/projects", tags=["colsland-history"])
router.include_router(collab.router, prefix="/collab", tags=["colsland-collab"])
router.include_router(todos.router, prefix="/todos", tags=["colsland-todos"])
router.include_router(bot.router, prefix="/bot", tags=["colsland-bot"])
