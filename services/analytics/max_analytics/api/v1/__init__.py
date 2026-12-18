from fastapi import APIRouter

from . import admin, assistant, auth, health, market, me, notifications

router = APIRouter()
router.include_router(health.router)
router.include_router(auth.router)
router.include_router(me.router)
router.include_router(market.router)
router.include_router(notifications.router)
router.include_router(assistant.router)
router.include_router(admin.router)
