"""
AGENTS/__INIT__.PY - AutoMedia 6 ta AI Agent + Yagona AI Manager.
"""
from agents.ai_manager import (
    run_analytics_pipeline,
    run_comment_pipeline,
    run_post_pipeline,
    run_verified_image_pipeline,
)
from agents.analytics_agent import analyze_channel_performance, collect_channel_snapshot
from agents.comment_agent import generate_comment_reply
from agents.content_creator import create_post_draft, ensure_channel_viral_strategy
from agents.image_creator import create_post_image
from agents.moderator_agent import (
    evaluate_message_safety,
    get_cached_bot_info,
    is_admin_of_cached,
)
from agents.quality_controller import (
    generate_and_verify_post,
    review_comment_reply,
    review_image,
    review_post_draft,
)

__all__ = [
    "run_post_pipeline",
    "run_comment_pipeline",
    "run_verified_image_pipeline",
    "run_analytics_pipeline",
    "create_post_draft",
    "ensure_channel_viral_strategy",
    "create_post_image",
    "generate_comment_reply",
    "review_post_draft",
    "review_image",
    "review_comment_reply",
    "generate_and_verify_post",
    "evaluate_message_safety",
    "get_cached_bot_info",
    "is_admin_of_cached",
    "collect_channel_snapshot",
    "analyze_channel_performance",
]
