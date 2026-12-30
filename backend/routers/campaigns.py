"""Local, single-user campaign API."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from backend.schemas.campaign import (
    Campaign,
    CampaignCreate,
    CancelRequest,
    GenerateRequest,
    GenerationStatus,
    InteractionResponse,
    VideoResult,
)
from backend.services.campaigns import CampaignService

router = APIRouter(prefix="/campaigns", tags=["Campaigns"])


async def campaigns(request: Request) -> CampaignService:
    return request.app.state.campaigns


Service = Annotated[CampaignService, Depends(campaigns)]
NOT_FOUND = {404: {"description": "Campaign not found"}}
CONFLICT = {
    **NOT_FOUND,
    409: {"description": "Operation conflicts with the current campaign state"},
}


@router.post("", status_code=201)
async def create_campaign(brief: CampaignCreate, service: Service) -> Campaign:
    """Store a draft and build its prompt without contacting Ludyte."""
    return await service.create(brief)


@router.get("")
async def list_campaigns(service: Service) -> list[Campaign]:
    return await service.list_campaigns()


@router.get("/{campaign_id}", responses=NOT_FOUND)
async def get_campaign(campaign_id: UUID, service: Service) -> Campaign:
    return await service.get(campaign_id)


@router.post("/{campaign_id}/generate", status_code=202, responses=CONFLICT)
async def generate(
    campaign_id: UUID, confirmation: GenerateRequest, service: Service
) -> GenerationStatus:
    """Schedule one video. Explicit confirmation may consume Ludyte credits."""
    return await service.start(campaign_id)


@router.get("/{campaign_id}/status", responses=NOT_FOUND)
async def generation_status(campaign_id: UUID, service: Service) -> GenerationStatus:
    """Read the cached state without contacting Ludyte."""
    return await service.get(campaign_id)


@router.post(
    "/{campaign_id}/resume",
    status_code=202,
    responses={
        **CONFLICT,
        502: {"description": "Ludyte could not verify the existing run"},
        503: {"description": "Ludyte temporarily unavailable"},
    },
)
async def resume(campaign_id: UUID, service: Service) -> GenerationStatus:
    """Check the existing Task and resume local monitoring. Never submit a new request."""
    return await service.resume(campaign_id)


@router.post("/{campaign_id}/respond", status_code=202, responses=CONFLICT)
async def respond(
    campaign_id: UUID, response: InteractionResponse, service: Service
) -> GenerationStatus:
    """Submit an explicit answer matching the open interaction and its revision."""
    return await service.respond(campaign_id, response)


@router.post("/{campaign_id}/cancel", status_code=202, responses=CONFLICT)
async def cancel(
    campaign_id: UUID, confirmation: CancelRequest, service: Service
) -> GenerationStatus:
    """Request cancellation. Check status for the confirmed provider outcome."""
    return await service.cancel(campaign_id)


@router.get(
    "/{campaign_id}/result",
    responses={
        404: {"description": "Campaign or completed video not found"},
        502: {"description": "Upstream result error"},
        503: {"description": "Ludyte temporarily unavailable"},
    },
)
async def video_result(campaign_id: UUID, response: Response, service: Service) -> VideoResult:
    """Read completed video metadata and a current authorized link if available."""
    response.headers["Cache-Control"] = "private, no-store"
    return await service.result(campaign_id)
