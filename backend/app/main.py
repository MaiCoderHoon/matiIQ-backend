from fastapi import APIRouter, FastAPI

from app.routers import chat, diagnose, mandis, pools, schemes, soil, weather

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness check endpoint."""
    return {"status": "ok"}


app = FastAPI(title="matiIQ Backend")
app.add_exception_handler(pools.PoolJoinError, pools.pool_join_error_handler)
app.include_router(router)
app.include_router(mandis.router)
app.include_router(pools.router)
app.include_router(diagnose.router)
app.include_router(soil.router)
app.include_router(chat.router)
app.include_router(weather.router)
app.include_router(schemes.router)
