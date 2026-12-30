"""Public campaign API. Provider media links appear only on the result route."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StrictBool, field_validator

from backend.services.generation import State

ShortText = Annotated[str, Field(min_length=1, max_length=200)]
Description = Annotated[str, Field(min_length=1, max_length=2000)]
CampaignState = Literal["draft"] | State
Monitoring = Literal[
    "idle",
    "starting",
    "submitting",
    "monitoring",
    "responding",
    "cancelling",
    "uncertain",
    "timed_out",
    "disconnected",
]


class CampaignCreate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        frozen=True,
        json_schema_extra={
            "examples": [
                {
                    "campaign_name": "Builders NYC Promotional Campaign",
                    "brand_name": "Builders NYC",
                    "product_description": "A community for developers and technology enthusiasts in New York City.",
                    "target_audience": "Software developers, students, and aspiring founders",
                    "platform": "Instagram Reels",
                    "objective": "Increase event registrations",
                    "tone": "Energetic and welcoming",
                    "visual_style": "Cinematic",
                    "duration_seconds": 10,
                    "aspect_ratio": "9:16",
                    "call_to_action": "Build. Connect. Create.",
                    "audio_policy": "prompt_only",
                    "audio_instructions": "Friendly, energetic voiceover introducing the community.",
                    "additional_instructions": "Show people collaborating on laptops and presenting projects.",
                }
            ]
        },
    )

    campaign_name: ShortText
    brand_name: ShortText
    product_description: Description
    target_audience: Description
    platform: ShortText
    objective: Description
    tone: ShortText
    visual_style: ShortText
    duration_seconds: int = Field(strict=True, ge=1, le=3600)
    aspect_ratio: str = Field(pattern=r"^[1-9][0-9]{0,3}:[1-9][0-9]{0,3}$")
    call_to_action: ShortText
    audio_policy: Literal["no_audio", "prompt_only"]
    audio_instructions: Description | None = None
    additional_instructions: Description | None = None


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_generation: StrictBool

    @field_validator("confirm_generation")
    @classmethod
    def require_confirmation(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Explicit generation confirmation is required.")
        return value


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_cancellation: StrictBool

    @field_validator("confirm_cancellation")
    @classmethod
    def require_confirmation(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Explicit cancellation confirmation is required.")
        return value


class InteractionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    interaction_id: str = Field(min_length=1, max_length=512)
    revision: int = Field(strict=True, ge=0)
    answer: dict[str, Any]


class PendingInteraction(BaseModel):
    interaction_id: str
    revision: int
    kind: Literal["plan_review", "question", "input_request"]
    prompt: str
    response_schema: dict
    pending_questions: list[dict]
    context: dict


class CampaignError(BaseModel):
    code: str
    message: str


class GenerationStatus(BaseModel):
    campaign_id: UUID
    status: CampaignState = "draft"
    monitoring: Monitoring = "idle"
    updated_at: datetime
    session_id: str | None = None
    task_run_id: str | None = None
    current_run_id: str | None = None
    child_run_ids: list[str] = Field(default_factory=list)
    progress_percent: int | None = None
    estimated_wait_seconds: int | None = None
    pending_interaction: PendingInteraction | None = None
    error: CampaignError | None = None
    task_url: HttpUrl | None = None


class Campaign(GenerationStatus):
    brief: CampaignCreate
    prompt: str
    created_at: datetime


class VideoResult(BaseModel):
    campaign_id: UUID
    session_id: str
    task_run_id: str
    run_id: str
    result_id: str
    asset_id: str | None
    content_type: str | None
    download_url: HttpUrl | None = Field(repr=False)
    url_expires_at: datetime | None
    task_url: HttpUrl | None
