from fastapi import APIRouter, FastAPI

from app.routers import mandis

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness check endpoint."""
    return {"status": "ok"}


app = FastAPI(title="matiIQ Backend")
app.include_router(router)
app.include_router(mandis.router)
