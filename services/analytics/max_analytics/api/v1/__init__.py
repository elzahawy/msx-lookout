from fastapi import APIRouter

from . import admin, auth, health, me

router = APIRouter()
router.include_router(health.router)
router.include_router(auth.router)
router.include_router(me.router)
router.include_router(admin.router)
