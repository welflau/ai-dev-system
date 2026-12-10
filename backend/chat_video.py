"""聊天里即时生成视频：确认卡点「生成」后入队，后台生成，完成后经 SSE 推回聊天。

一次聊天调用的总预算只有几百秒，而一段视频从提交到下载常常要几分钟（排队为主），
所以不在对话轮里同步等：这里只负责入队 + 后台任务 + 完成通知。真正提交 / 轮询 / 下载
走 cloud_video 公共层（LightAI / 鼠鼠 MiniMax H3 共用队列）。

约束：
- 必须在事件循环里调用（后台任务用 asyncio.create_task）。
- 只依赖 L2：database / events / cloud_video / materials / repositories。
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

import config
from database import db
from events import event_manager
from materials.registry import abs_from_rel
from utils import generate_id, now_iso

logger = logging.getLogger("chat_video")

# 全局聊天的消息 project_id 用这个哨兵值（见 message_recording.record_global_reply）。
GLOBAL_PROJECT = "__global__"

# 界面选项 → 各后端原生取值。LightAI（可灵）用简短比例串；鼠鼠 H3 必须整串。
ASPECTS = {
    "16:9": "16:9 (Widescreen)", "9:16": "9:16 (Portrait Widescreen)", "1:1": "1:1 (Square)",
    "4:3": "4:3 (Standard)", "3:4": "3:4 (Portrait Standard)", "21:9": "21:9 (Ultrawide)",
}
RESOLUTIONS = {"480p": "0.4", "720p": "1", "1080p": "2"}   # 鼠鼠：480P / 768P / 1080P
PROVIDERS = ("lightai", "minimax_h3")
MIN_DURATION, MAX_DURATION = 4, 15          # 鼠鼠 4~15 秒；可灵 3~15，取交集

GENERATED_DIR = config.BASE_DIR / "generated-videos"
VIDEO_TIMEOUT_S = 1800                       # 排队 15 分钟上限 + 生成 + 下载的兜底

_RUNNING_TASKS: set = set()


class CardMissing(ValueError):
    pass


class CardConflict(ValueError):
    pass


def normalize_options(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把模型 / 前端传来的参数归一化；不合法的值换成默认值。"""
    raw = data if isinstance(data, dict) else {}
    provider = str(raw.get("provider") or "lightai").strip().lower()
    if provider not in PROVIDERS:
        provider = "lightai"
    ratio = str(raw.get("aspect_ratio") or "16:9").strip()
    if ratio not in ASPECTS:
        ratio = "16:9"
    resolution = str(raw.get("resolution") or "720p").strip().lower()
    if resolution not in RESOLUTIONS:
        resolution = "720p"
    try:
        duration = float(raw.get("duration") or 5)
    except (TypeError, ValueError):
        duration = 5.0
    duration = max(MIN_DURATION, min(duration, MAX_DURATION))
    prompt = str(raw.get("prompt") or "").strip()
    use_image = str(raw.get("use_image") or "").strip().lower() in ("1", "true", "yes", "是")
    return {
        "prompt": prompt, "provider": provider, "duration": int(duration) if duration.is_integer() else duration,
        "aspect_ratio": ratio, "resolution": resolution, "use_image": use_image,
    }


def card_payload(opts: Dict[str, Any]) -> Dict[str, Any]:
    """确认卡的 action 数据。"""
    return {
        "type": "generate_video",
        "prompt": opts["prompt"],
        "provider": opts["provider"],
        "duration": opts["duration"],
        "aspect_ratio": opts["aspect_ratio"],
        "resolution": opts["resolution"],
        "use_image": opts["use_image"],
    }


def tag_of(request_id: str) -> str:
    return f"[VIDEO_PENDING:{request_id}]"


def request_id_of(tag: str) -> str:
    """从占位标签里取请求 id；不是这种标签时原样返回去空白的串。"""
    text = str(tag or "").strip()
    return text[len("[VIDEO_PENDING:"):-1] if text.startswith("[VIDEO_PENDING:") and text.endswith("]") else text


async def latest_session_image(session_id: str) -> str:
    """会话里用户最近上传的一张图（本地路径）；没有则返回空串。"""
    if not session_id:
        return ""
    try:
        row = await db.fetch_one(
            "SELECT rel_path FROM session_materials WHERE session_id=? AND origin='upload' "
            "AND status!='deleted' AND mime LIKE 'image/%' ORDER BY created_at DESC LIMIT 1",
            (session_id,),
        )
    except Exception as exc:
        logger.debug("读取会话图片失败: %s", exc)
        return ""
    if not row or not row["rel_path"]:
        return ""
    path = abs_from_rel(row["rel_path"])
    return str(path) if path.is_file() else ""


async def _enqueue(fields: Dict[str, Any], *, confirm_card: bool) -> tuple[str, bool]:
    """写入请求；从确认卡来时，请求和卡片状态在同一次事务里提交。返回 (tag, 是否新入队)。"""
    if not confirm_card or not fields["message_id"]:
        await db.insert("video_requests", fields)
        return tag_of(fields["id"]), True
    # 请求行的 project_id 全局时存空串，但卡片消息的 project_id 是哨兵值
    pid = fields["project_id"] or GLOBAL_PROJECT
    mid = fields["message_id"]
    async with db.transaction() as conn:
        async with conn.execute(
            "SELECT action_type,action_state,action_result,session_id FROM chat_messages WHERE id=? AND project_id=?",
            (mid, pid),
        ) as cur:
            card = await cur.fetchone()
        if not card or (fields["session_id"] and fields["session_id"] != card["session_id"]):
            raise CardMissing("当前会话没有这张生视频卡片")
        if card["action_type"] != "generate_video":
            raise CardConflict("这不是待确认的生视频卡片")
        if card["action_state"] == "executed":
            # 卡片已确认过：沿用已入队的请求，不重复提交（不信任客户端补传的结果）。
            async with conn.execute(
                "SELECT id FROM video_requests WHERE message_id=? ORDER BY created_at,rowid LIMIT 1", (mid,),
            ) as cur:
                prior = await cur.fetchone()
            if prior:
                return tag_of(prior["id"]), False
        if card["action_state"] not in (None, "", "pending"):
            raise CardConflict("生视频卡片已处理")
        await conn.execute(
            """INSERT INTO video_requests(id,project_id,provider,prompt,first_frame,duration,aspect_ratio,resolution,
                       status,session_id,message_id,created_at,updated_at)
               VALUES(:id,:project_id,:provider,:prompt,:first_frame,:duration,:aspect_ratio,:resolution,
                      'waiting',:session_id,:message_id,:created_at,:updated_at)""",
            fields,
        )
        await conn.execute(
            "UPDATE chat_messages SET action_state='executed',action_result=? WHERE project_id=? AND id=?",
            (json.dumps({"tag": tag_of(fields["id"])}), pid, mid),
        )
    return tag_of(fields["id"]), True


async def request_video(
    *,
    prompt: str,
    provider: str = "lightai",
    duration=5,
    aspect_ratio: str = "16:9",
    resolution: str = "720p",
    use_image: bool = False,
    project_id: str = "",
    session_id: str = "",
    message_id: str = "",
    confirm_card: bool = True,
) -> str:
    """确认卡点「生成」后调用。返回占位标签 [VIDEO_PENDING:ID]，后台开始生成。"""
    opts = normalize_options({
        "prompt": prompt, "provider": provider, "duration": duration,
        "aspect_ratio": aspect_ratio, "resolution": resolution, "use_image": use_image,
    })
    if not opts["prompt"]:
        raise ValueError("prompt 不能为空")
    # 全局聊天的卡片消息 project_id 是哨兵值，按它查
    pid = project_id or (GLOBAL_PROJECT if confirm_card and message_id else "")
    first_frame = ""
    if opts["use_image"]:
        first_frame = await latest_session_image(session_id)
        if not first_frame:
            raise ValueError("会话里没有可用的图片，无法作为首帧；请先发一张图，或取消「用图作首帧」")
    now = now_iso()
    fields = {
        "id": generate_id("VID"),
        "project_id": pid if pid != GLOBAL_PROJECT else "",
        "provider": opts["provider"],
        "prompt": opts["prompt"],
        "first_frame": first_frame,
        "duration": opts["duration"],
        "aspect_ratio": opts["aspect_ratio"],
        "resolution": opts["resolution"],
        "session_id": session_id,
        "message_id": message_id,
        "created_at": now,
        "updated_at": now,
    }
    tag, queued = await _enqueue(fields, confirm_card=confirm_card)
    if queued:
        task = asyncio.create_task(_run(fields["id"]))
        _RUNNING_TASKS.add(task)
        task.add_done_callback(_RUNNING_TASKS.discard)
    return tag


async def get_request(store, request_id: str) -> Optional[Dict[str, Any]]:
    return await store.fetch_one("SELECT * FROM video_requests WHERE id=?", (request_id,))


def public_status(row: Dict[str, Any]) -> Dict[str, Any]:
    """给前端的任务状态；不带本地路径。"""
    done = row["status"] == "done"
    return {
        "request_id": row["id"],
        "status": row["status"],
        "provider": row["provider"],
        "duration": row["duration"],
        "aspect_ratio": row["aspect_ratio"],
        "resolution": row["resolution"],
        "result_url": row["result_url"] if done else "",
        "error": row["error"] or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


async def _set_status(request_id: str, status: str, **fields) -> None:
    fields["status"] = status
    fields["updated_at"] = now_iso()
    sets = ", ".join(f"{k}=?" for k in fields)
    await db.execute(f"UPDATE video_requests SET {sets} WHERE id=?", (*fields.values(), request_id))


async def _publish(project_scope: str, event: str, data: Dict[str, Any]) -> None:
    if project_scope and project_scope != GLOBAL_PROJECT:
        await event_manager.publish_to_project(project_scope, event, data)
    else:
        await event_manager.publish("global", event, data)


async def _first_frame_bytes(path_text: str) -> tuple[bytes, str, str]:
    """读首帧图，返回 (数据, 文件名, MIME)。"""
    path = Path(path_text)
    raw = await asyncio.to_thread(path.read_bytes)
    suffix = path.suffix.lower().lstrip(".")
    mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp",
            "gif": "image/gif", "bmp": "image/png"}.get(suffix, "image/png")
    return raw, f"first.{suffix or 'png'}", mime


async def _generate(row: Dict[str, Any]) -> Dict[str, Any]:
    from cloud_video.client import CloudVideoFile, generate_video_with_provider
    import cloud_video.lightai as lightai

    dest = GENERATED_DIR / f"{row['id']}.mp4"
    dest.parent.mkdir(parents=True, exist_ok=True)
    common = dict(prompt=row["prompt"], dest=dest, project_id=row["project_id"] or "", duration=row["duration"])
    if row["provider"] == "minimax_h3":
        files = None
        if row["first_frame"]:
            raw, name, mime = await _first_frame_bytes(row["first_frame"])
            files = [CloudVideoFile(field="first_frame", filename=name, mime=mime, data=raw)]
        return await generate_video_with_provider(
            "minimax_h3", aspect_ratio=ASPECTS.get(row["aspect_ratio"], "16:9 (Widescreen)"),
            resolution=RESOLUTIONS.get(row["resolution"], "1"), files=files, **common,
        )
    # LightAI（可灵）：比例是简短串；首帧图必须是 URL，本地文件先传到 LightAI 的 COS
    req: Dict[str, Any] = {"duration": row["duration"], "aspect_ratio": row["aspect_ratio"]}
    if row["first_frame"]:
        url = await lightai.resolve_media_url(row["first_frame"])
        if not url:
            raise ValueError("首帧图上传到 LightAI 失败；可以改用鼠鼠 MiniMax H3，或不带首帧图")
        req["first_frame"] = url
    return await generate_video_with_provider("lightai", lightai_req=req, **common)


async def _run(request_id: str) -> None:
    """后台：生成一段视频并把结果推回聊天。任务自己的异常都要落到任务记录上。"""
    row = await get_request(db, request_id)
    if not row:
        return
    notice = {"request_id": request_id, "message_id": row["message_id"] or "",
              "session_id": row["session_id"] or ""}
    try:
        await _set_status(request_id, "running")
        result = await asyncio.wait_for(_generate(row), VIDEO_TIMEOUT_S)
        dest = GENERATED_DIR / f"{request_id}.mp4"
        if not dest.is_file() or not dest.stat().st_size:
            raise ValueError("生成结束但没有拿到视频文件")
        await _set_status(request_id, "done", result_url=f"/generated-videos/{request_id}.mp4",
                          result_path=str(dest), external_task_id=str(result.get("task_id") or ""))
    except asyncio.TimeoutError:
        await _set_status(request_id, "failed", error=f"生成超时（超过 {VIDEO_TIMEOUT_S // 60} 分钟），请重新提交")
    except Exception as exc:
        logger.warning("聊天生视频失败 %s: %s", request_id, exc)
        await _set_status(request_id, "failed", error=str(exc)[:500] or type(exc).__name__)
    finally:
        final = await get_request(db, request_id)
        if final:
            try:
                await _publish(row["project_id"] or GLOBAL_PROJECT, "video_generated",
                               {**notice, **public_status(final)})
            except Exception as exc:
                logger.warning("生视频结果推送失败 %s: %s", request_id, exc)


async def fail_interrupted() -> int:
    """进程启动时调用：上次退出时还在生成的任务不可能再有人跟进，标成失败。"""
    try:
        cursor = await db.execute(
            "UPDATE video_requests SET status='failed',error='服务重启，生成中断，请重新提交',updated_at=? "
            "WHERE status IN ('waiting','running')", (now_iso(),),
        )
        return int(cursor.rowcount or 0)
    except Exception as exc:
        logger.debug("清理中断的生视频任务失败: %s", exc)
        return 0
