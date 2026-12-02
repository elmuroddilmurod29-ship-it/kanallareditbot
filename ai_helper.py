"""
AI_HELPER.PY - Orqaga moslik (Compatibility) fasadi.
Barcha AI funksiyalari agents/ va services/ modullariga ko'chirilgan.
"""
from agents.content_creator import (
    calculate_similarity,
    create_post_draft,
    ensure_channel_viral_strategy,
    is_duplicate_topic,
)
from agents.quality_controller import generate_and_verify_post, review_post_draft
from services.llm_client import ask_gemini_async as ask_gemini_ai
from services.llm_client import get_gemini_client as get_genai_client
from services.media_service import search_pexels_image, search_youtube_video

__all__ = [
    "get_genai_client",
    "calculate_similarity",
    "is_duplicate_topic",
    "search_youtube_video",
    "search_pexels_image",
    "ensure_channel_viral_strategy",
    "create_post_draft",
    "review_post_draft",
    "generate_and_verify_post",
    "ask_gemini_ai",
]
