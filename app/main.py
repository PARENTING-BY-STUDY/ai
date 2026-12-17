from fastapi import FastAPI

from app.api.health import router as health_router
from app.api.v1.router import router
from app.core.lifespan import lifespan

app = FastAPI(title="Parenting by Study AI", lifespan=lifespan)
app.include_router(health_router)
app.include_router(router, prefix="/internal/ai/v1")
