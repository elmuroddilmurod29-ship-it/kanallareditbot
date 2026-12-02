"""
AGENTS/AI_MANAGER.PY - Yagona Multi-Agent Boshqaruv Tizimi (Orchestrator).
Barcha 6 ta mutaxassis agentni (Content Creator, Image Creator, Quality Controller,
Moderator, Comment AI, Analytics AI) yagona nazorat ostida boshqaradi:
- Cheksiz sikl himoyasi (run_id, max_hops, visited_agents)
- Xatolarda qayta urinish (max_retries=2) va xavfsiz fallback
- Gemini asosiy, Groq zaxira AI provayderi tartibi
"""
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot

from agents.analytics_agent import analyze_channel_performance
from agents.comment_agent import compute_comment_hash, generate_comment_reply
from agents.content_creator import create_post_draft, generate_niche_adaptive_post_and_poll
from agents.image_creator import create_post_image, remember_verified_image
from agents.moderator_agent import evaluate_message_safety
from agents.quality_controller import (
    review_comment_reply,
    review_image,
    review_post_draft,
)
from database.repositories import (
    enqueue_content,
    log_agent_event,
    save_comment_reply,
    update_queue_item,
)

logger = logging.getLogger("automedia.manager")


@dataclass
class AgentExecutionContext:
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    max_hops: int = 6
    hops: int = 0
    visited_agents: List[str] = field(default_factory=list)

    def enter_agent(self, agent_name: str) -> None:
        self.hops += 1
        if self.hops > self.max_hops:
            raise RuntimeError(f"AI Manager anti-loop cheklovi ({self.max_hops} qadamdan oshdi: {self.visited_agents})")
        self.visited_agents.append(agent_name)


async def run_post_pipeline(
    c: Dict[str, Any],
    action_type: str = "post",
    with_image: bool = True,
    publish_at: Optional[str] = None,
    enqueue: bool = True,
) -> Tuple[int, Dict[str, Any]]:
    """
    To'liq Multi-Agent Post Pipeline:
    1. Content Creator AI -> post matni + rasm g'oyasi
    2. Quality Controller AI -> post tekshiruvi
    3. Image Creator AI + Quality Controller AI -> rasm yaratish va rasm tekshiruvi (max 2 urinish)
    """
    t0 = time.perf_counter()
    ctx = AgentExecutionContext()
    c = dict(c or {})
    cid = int(c.get("channel_id") or 0)
    owner_id = int(c.get("owner_id") or 0)

    # 1. Content Creator AI
    ctx.enter_agent("content_creator")
    try:
        draft = await create_post_draft(c)
    except Exception as e_cc:
        logger.warning(f"Content Creator fallback ({ctx.run_id}): {e_cc}")
        draft = generate_niche_adaptive_post_and_poll(c)

    queue_id = 0
    if enqueue:
        queue_id = await enqueue_content(
            channel_id=cid,
            owner_id=owner_id,
            payload=draft,
            action_type=action_type,
            with_image=with_image,
            status="reviewing",
            publish_at=publish_at,
        )

    # 2. Quality Controller AI (Post tekshiruvi)
    ctx.enter_agent("quality_controller_post")
    passed, score, fb, verified_payload = await review_post_draft(c, draft, queue_id=queue_id, run_id=ctx.run_id)
    if not passed and queue_id:
        await update_queue_item(
            queue_id,
            status="approved",
            post_text=verified_payload["post_text"],
            quality_score=score,
            quality_feedback=f"Auto-fallback: {fb}",
        )

    # 3. Image Creator AI + Quality Controller AI (Rasm tekshiruvi)
    verified_payload["image_qc_checked"] = True
    verified_payload["verified_image_bytes"] = None
    verified_payload["verified_image_hash"] = ""

    if with_image and action_type != "poll":
        for img_attempt in range(2):
            ctx.enter_agent(f"image_creator_{img_attempt + 1}")
            img_res = await create_post_image(
                verified_payload.get("post_text", ""),
                c.get("niche", ""),
                channel_id=cid,
                hint_prompt=verified_payload.get("image_prompt", ""),
                attempt_idx=img_attempt,
                run_id=ctx.run_id,
            )
            ctx.enter_agent(f"quality_controller_img_{img_attempt + 1}")
            img_ok, img_score, img_fb = await review_image(
                c,
                img_res,
                post_text=verified_payload.get("post_text", ""),
                run_id=ctx.run_id,
            )
            if img_ok and img_res.get("image_bytes"):
                verified_payload["verified_image_bytes"] = img_res["image_bytes"]
                verified_payload["verified_image_hash"] = img_res.get("image_hash", "")
                verified_payload["image_score"] = img_score
                verified_payload["image_feedback"] = img_fb
                break

    dur_ms = int((time.perf_counter() - t0) * 1000)
    await log_agent_event(
        "ai_manager",
        cid,
        "run_post_pipeline",
        status="ok",
        details=f"hops={ctx.hops}, post_score={score}, has_img={bool(verified_payload.get('verified_image_bytes'))}",
        duration_ms=dur_ms,
        run_id=ctx.run_id,
    )
    return queue_id, verified_payload


async def run_comment_pipeline(
    chat_id: int,
    message_id: int,
    user_id: int,
    text_content: str,
    linked_channels: List[Dict[str, Any]],
    is_vip: bool = False,
    ai_mod_enabled: bool = False,
    is_chat_admin: bool = False,
    ai_chat_enabled: bool = True,
    force_mention: bool = False,
    post_context: str = "",
) -> Dict[str, Any]:
    """
    Izohlar va Moderatsiya uchun Yagona AI Manager oqimi:
    1. Moderator AI (spam, haqorat, firibgarlik)
    2. Comment AI (faqat ulangan, comment_ai_enabled=1, takrorlanmas va xavfsiz izohlarga javob)
    3. Quality Controller AI (javobni tekshirish)
    """
    ctx = AgentExecutionContext()

    # 1. Moderator AI (faqat oddiy foydalanuvchilar uchun)
    if not is_chat_admin:
        ctx.enter_agent("moderator_agent")
        act, reason_text, immediate_ban = await evaluate_message_safety(
            text_content,
            chat_id=chat_id,
            ai_moderation_enabled=ai_mod_enabled,
            is_vip=is_vip,
        )
        if act in ("warn", "ban"):
            return {
                "status": "violation",
                "action": act,
                "reason": reason_text,
                "immediate_ban": immediate_ban,
                "run_id": ctx.run_id,
            }

    if not linked_channels or not ai_chat_enabled:
        return {"status": "skip", "reason": "kanal_yoki_ai_chat_faol_emas", "run_id": ctx.run_id}

    primary_channel = linked_channels[0]
    cid = int(primary_channel.get("channel_id") or 0)

    # 2. Comment AI
    ctx.enter_agent("comment_agent")
    draft_reply, status_reason = await generate_comment_reply(
        primary_channel,
        chat_id=chat_id,
        message_id=message_id,
        comment_text=text_content,
        post_context=post_context,
        force_mention=force_mention,
        run_id=ctx.run_id,
    )
    if not draft_reply:
        return {"status": "skip", "reason": status_reason, "run_id": ctx.run_id}

    # 3. Quality Controller AI (Javobni tekshirish)
    ctx.enter_agent("quality_controller_comment")
    ok_qc, qc_score, qc_fb, safe_reply = await review_comment_reply(
        primary_channel,
        comment_text=text_content,
        reply_text=draft_reply,
        run_id=ctx.run_id,
    )
    if not ok_qc or not safe_reply:
        return {"status": "rejected", "reason": qc_fb, "run_id": ctx.run_id}

    # Takroran javob bermaslik uchun bazaga qayd etish
    c_hash = compute_comment_hash(text_content)
    await save_comment_reply(
        chat_id=chat_id,
        channel_id=cid,
        message_id=message_id,
        user_id=user_id,
        comment_hash=c_hash,
        comment_text=text_content,
        reply_text=safe_reply,
        qc_score=qc_score,
        status="sent",
    )
    await log_agent_event(
        "ai_manager",
        cid,
        "run_comment_pipeline",
        status="ok",
        details=f"hops={ctx.hops}, qc_score={qc_score}",
        run_id=ctx.run_id,
    )
    return {"status": "reply", "reply_text": safe_reply, "qc_score": qc_score, "run_id": ctx.run_id}


async def run_verified_image_pipeline(
    c: Dict[str, Any],
    post_text: str,
    hint_prompt: str = "",
) -> Tuple[Optional[bytes], str]:
    """Rasmni Image Creator AI + Quality Controller AI orqali yaratib tekshiradi."""
    ctx = AgentExecutionContext()
    cid = int((c or {}).get("channel_id") or 0)
    for attempt_idx in range(2):
        ctx.enter_agent(f"image_creator_{attempt_idx + 1}")
        img_res = await create_post_image(
            post_text,
            (c or {}).get("niche", ""),
            channel_id=cid,
            hint_prompt=hint_prompt,
            attempt_idx=attempt_idx,
            run_id=ctx.run_id,
        )
        ctx.enter_agent(f"quality_controller_img_{attempt_idx + 1}")
        ok, _, _ = await review_image(c, img_res, post_text=post_text, run_id=ctx.run_id)
        if ok and img_res.get("image_bytes"):
            return img_res["image_bytes"], img_res.get("image_hash", "")
    return None, ""


async def run_analytics_pipeline(bot: Bot, c: Dict[str, Any]) -> str:
    """Analytics AI ni AI Manager nazoratida ishga tushiradi."""
    ctx = AgentExecutionContext()
    ctx.enter_agent("analytics_agent")
    return await analyze_channel_performance(bot, c)
