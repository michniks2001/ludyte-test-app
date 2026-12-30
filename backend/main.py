from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.config import Settings, configure_logging
from backend.routers.health import router
from backend.services.ludyte import LudyteClient


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings()
    configure_logging(settings)
    app.state.ludyte = LudyteClient(settings)
    try:
        yield
    finally:
        await app.state.ludyte.close()


app = FastAPI(title="AI Ad Campaign Generator", version="0.1.0", lifespan=lifespan)
app.include_router(router, prefix="/api")
