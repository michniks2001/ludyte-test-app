from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from backend.config import Settings, configure_logging
from backend.database.connection import open_database
from backend.repositories.campaigns import CampaignRepository
from backend.routers.campaigns import router as campaigns_router
from backend.routers.health import router as health_router
from backend.services.campaigns import CampaignProblem, CampaignService
from backend.services.ludyte import LudyteClient


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings()
    configure_logging(settings)
    async with open_database(settings.campaign_db_path) as db:
        app.state.repository = CampaignRepository(db)
        app.state.ludyte = LudyteClient(settings)
        app.state.campaigns = CampaignService(app.state.ludyte, app.state.repository)
        try:
            await app.state.campaigns.mark_interrupted()
            yield
        finally:
            try:
                await app.state.campaigns.close()
            finally:
                await app.state.ludyte.close()


app = FastAPI(title="AI Ad Campaign Generator", version="0.1.0", lifespan=lifespan)
app.include_router(health_router, prefix="/api")
app.include_router(campaigns_router, prefix="/api")


@app.exception_handler(CampaignProblem)
async def campaign_error(request: Request, exc: CampaignProblem) -> JSONResponse:
    content = {"detail": exc.detail}
    if exc.result:
        content.update(exc.result.model_dump(mode="json"))
    return JSONResponse(
        status_code=exc.status, content=content, headers={"Cache-Control": "no-store"}
    )
