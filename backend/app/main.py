from fastapi import APIRouter, FastAPI

from app.routers import mandis, pools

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
