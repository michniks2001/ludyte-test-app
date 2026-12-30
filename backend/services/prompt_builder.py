"""Deterministic creative direction and separate provider controls."""

from backend.schemas.campaign import CampaignCreate
from backend.services.generation import VideoRequest


def build_prompt(brief: CampaignCreate) -> str:
    lines = [
        f"Create one advertisement for {brief.brand_name} on {brief.platform}.",
        f'Show the brand name on screen exactly as written: "{brief.brand_name}"',
        f"Offer: {brief.product_description}",
        f"Audience: {brief.target_audience}",
        f"Objective: {brief.objective}",
        f"Visual style: {brief.visual_style}. Use original visuals without third-party logos.",
        f"Tone: {brief.tone}. Match the editing pace to the tone and platform.",
    ]
    if brief.additional_instructions:
        lines.append(f"Creative direction: {brief.additional_instructions}")
    if brief.audio_policy == "no_audio":
        lines.append("Keep the entire video silent, including narration, music and sound effects.")
    else:
        lines.append(f"Audio: {brief.audio_instructions or 'Use audio suited to this brief.'}")
        lines.append("Any music must be original. Do not recreate existing songs or recordings.")
    lines.append(f'End with this exact on-screen call to action: "{brief.call_to_action}"')
    return "\n".join(lines)


def build_video_request(brief: CampaignCreate) -> VideoRequest:
    return VideoRequest(
        text=build_prompt(brief),
        duration_seconds=brief.duration_seconds,
        aspect_ratio=brief.aspect_ratio,
        audio_policy=brief.audio_policy,
    )
