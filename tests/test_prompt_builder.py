import pytest

from backend.schemas.campaign import CampaignCreate
from backend.services.prompt_builder import build_prompt, build_video_request


@pytest.fixture
def brief():
    return CampaignCreate(**CampaignCreate.model_json_schema()["examples"][0])


def test_deterministic_brand_direction_and_typed_settings(brief):
    request = build_video_request(brief)
    assert request.text == build_prompt(brief) == build_prompt(brief.model_copy())
    for name in (
        "brand_name",
        "product_description",
        "target_audience",
        "platform",
        "objective",
        "tone",
        "visual_style",
        "call_to_action",
        "additional_instructions",
        "audio_instructions",
    ):
        assert getattr(brief, name) in request.text
    assert "original" in request.text and "existing songs" in request.text
    assert request.duration_seconds == 10 and request.aspect_ratio == "9:16"
    assert request.audio_policy == "prompt_only" and request.video_count == 1


def test_silence_overrides_voiceover(brief):
    request = build_video_request(brief.model_copy(update={"audio_policy": "no_audio"}))
    assert request.audio_policy == "no_audio"
    assert "silent" in request.text and brief.audio_instructions not in request.text


def test_optional_instructions(brief):
    prompt = build_prompt(
        brief.model_copy(
            update={
                "audio_instructions": None,
                "additional_instructions": None,
            }
        )
    )
    assert "None" not in prompt
    assert "music must be original" in prompt
