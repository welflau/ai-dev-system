"""
ImageProcessor — LightAI 图片生成后台处理器

负责：
1. 轮询 image_requests 表中 pending 的请求
2. 调用 LightAI API（create_async_task → poll task_status）
3. 下载生成的图片 → 保存到 G_ArtRes 资产库
4. 替换项目文档中的 [IMG_PENDING:id] 占位符 / 回填覆盖 ArtistAgent 占位图
5. 推送 SSE 事件通知前端刷新

支持的引擎（来自 LightAI 公开技能）：
  gemini   → nano-banana pro（推荐，model: gemini-3-pro-image-preview）
  gemini2  → nano-banana2（更快，model: gemini-3.1-flash-image-preview）
  jimeng   → 即梦（model: doubao-seedream-5-0-260128）
  midjourney → Midjourney v6
"""
from optional_effects import best_effort
import events
import git_manager
import json as _json
from engines.ue_assets import import_asset
from engines.ue_probe import probe_ucp
from runtime_facade import default_model_client
import asyncio
import json
import logging
import os
import ssl
import time
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any, Optional

from config import settings
from database import db
from repositories import image_requests
from utils import generate_id, now_iso

logger = logging.getLogger("image_processor")


class LightAIAuthError(Exception):
    """LightAI 鉴权失败（401/403 = Key 无效或已过期）。"""


class LightAISubmissionInterrupted(Exception):
    def __init__(self, reason, remote_id=""):
        super().__init__(reason)
        self.reason, self.remote_id = reason, remote_id


# 鉴权失败提醒防抖：1 分钟内只推一次 SSE，避免连续失败刷屏
_auth_notify_ts: float = 0.0
_AUTH_NOTIFY_INTERVAL = 60.0

# ── 生图并发控制 ──────────────────────────────────────────
# LightAI 服务端同一 key 只允许 1 个任务同时在生成，超出返回 429。
# 本地信号量把「create + poll 直到出图」整段串行化：超出并发上限的调用
# 在 `async with` 处排队等待，而不是撞 429 立即失败。
# Python 3.10+ 的 asyncio.Semaphore 不绑定事件循环，模块级创建安全。
_LIGHTAI_SEM: Optional[asyncio.Semaphore] = None


def _lightai_sem() -> asyncio.Semaphore:
    """惰性创建，避免 import 时 settings 还没加载完。"""
    global _LIGHTAI_SEM
    if _LIGHTAI_SEM is None:
        _LIGHTAI_SEM = asyncio.Semaphore(max(1, int(settings.LIGHTAI_MAX_CONCURRENT)))
    return _LIGHTAI_SEM


# 429 重试：每 15s 探一次，最多等 _LIGHTAI_429_MAX_WAIT 秒（默认 10 分钟）
_LIGHTAI_429_INTERVAL = 15.0
_LIGHTAI_429_MAX_WAIT = 600.0

# ── SSL（禁用证书验证，与 LightAI _common.py 一致）────────
_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE

# 引擎 → API 参数映射
_ENGINE_CONFIG = {
    "gemini": {
        "service_name": "foreign",
        "api_name": "Genai-banana2img",
        "model": "gemini-3-pro-image-preview",
        "poll_interval": 15,
        "max_wait": 600,
    },
    "gemini2": {
        "service_name": "foreign",
        "api_name": "Genai-banana2img",
        "model": "gemini-3.1-flash-image-preview",
        "poll_interval": 10,
        "max_wait": 300,
    },
    "jimeng": {
        "service_name": "volces_ark",
        "api_name": "image40_generate",
        "model": "doubao-seedream-5-0-260128",
        "poll_interval": 8,
        "max_wait": 180,
    },
    "midjourney": {
        "service_name": "Midjoumey",
        "api_name": "text2img",
        "model": "v6",
        "poll_interval": 15,
        "max_wait": 600,
    },
}


def _lightai_headers() -> dict:
    return {
        "Authorization": f"Bearer {settings.LIGHTAI_API_KEY}",
        "Content-Type": "application/json",
    }


def _lightai_post(path: str, body: dict, timeout: int = 60) -> dict:
    """同步调用 LightAI API（在 asyncio 线程池里运行）"""
    url = f"{settings.LIGHTAI_API_BASE.rstrip('/')}{path}"
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers=_lightai_headers())
    with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _lightai_get(path: str, timeout: int = 30) -> dict:
    url = f"{settings.LIGHTAI_API_BASE.rstrip('/')}{path}"
    req = urllib.request.Request(url, method="GET", headers=_lightai_headers())
    with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _collect_http_strings(node: Any, out: list, depth: int = 0) -> None:
    """递归收集任意嵌套结构里的 http(s) 字符串，保持遍历顺序。

    为什么要递归而不是枚举 key：LightAI 的 `data.result` 用**引擎特定的 key**
    装 URL —— 实测 gemini 返回的是 `banana2img_0`，不同引擎/批量张数还会变成
    `banana2img_1`、`text2img_0` 之类。原实现只认固定的
    url / image_url / output_url，于是 `status=2` 拿到了 URL 却提取不出来，
    `_poll_lightai_task` 返回 None，上层报「超时或被内容策略拒绝」——
    一个纯解析 bug 伪装成了 API 问题，排查时完全误导。

    depth 上限防御畸形响应里的深层嵌套（LightAI 实际只有 2-3 层）。
    """
    if depth > 6:
        return
    if isinstance(node, str):
        if node.startswith("http://") or node.startswith("https://"):
            out.append(node)
        return
    if isinstance(node, dict):
        for v in node.values():
            _collect_http_strings(v, out, depth + 1)
        return
    if isinstance(node, (list, tuple)):
        for v in node:
            _collect_http_strings(v, out, depth + 1)


def _extract_image_urls(result: dict) -> list:
    """从 LightAI 任务结果中提取图片 URL（兼容多种响应格式）。

    两段式：先按已知结构精确提取（顺序可控），再递归兜底捞漏的。
    精确路径在前是为了让「第一张图」的语义稳定 —— 批量生图时
    `_poll_lightai_task` 只取 urls[0]，不该依赖 dict 的遍历顺序。
    """
    urls: list = []
    data = result.get("data", result)
    if isinstance(data, dict):
        for list_key in ("images", "results"):
            items = data.get(list_key, [])
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict):
                        url = item.get("url") or item.get("image_url", "")
                        if url:
                            urls.append(url)
                    elif isinstance(item, str) and item.startswith("http"):
                        urls.append(item)
        for key in ("url", "image_url", "output_url"):
            val = data.get(key, "")
            if isinstance(val, str) and val.startswith("http"):
                urls.append(val)
        inner = data.get("result", {})
        if isinstance(inner, dict):
            for key in ("url", "image_url", "output_url"):
                val = inner.get(key, "")
                if isinstance(val, str) and val.startswith("http"):
                    urls.append(val)
            # 引擎特定 key（banana2img_0 等）—— 按 key 名排序保证批量顺序稳定
            for key in sorted(inner):
                val = inner[key]
                if isinstance(val, str) and val.startswith("http"):
                    urls.append(val)

    # 兜底：上面的结构都没命中时全局递归捞。放最后，不打乱精确路径的顺序。
    if not urls:
        _collect_http_strings(result, urls)
        if urls:
            logger.info("LightAI 响应结构未知，递归兜底提取到 %d 个 URL", len(urls))

    return list(dict.fromkeys(urls))  # 去重保序


async def _create_lightai_task(req: dict) -> Optional[str]:
    """提交生图任务，返回 task_id"""
    engine = req.get("engine") or settings.LIGHTAI_IMAGE_ENGINE
    cfg = _ENGINE_CONFIG.get(engine, _ENGINE_CONFIG["gemini"])

    task_json: dict = {"model": cfg["model"], "prompt": req["prompt"]}

    if engine in ("gemini", "gemini2"):
        if req.get("aspect_ratio"):
            task_json["aspect_ratio"] = req["aspect_ratio"]
        task_json["image_size"] = req.get("image_size", "2K")
    elif engine == "jimeng":
        task_json["size"] = req.get("image_size", "2K")
        task_json["watermark"] = False
    elif engine == "midjourney":
        task_json = {"text": req["prompt"]}
        if req.get("aspect_ratio"):
            task_json["aspect_ratio"] = req["aspect_ratio"]

    payload = {
        "service_name": cfg["service_name"],
        "api_name": cfg["api_name"],
        "app_info": {"model": cfg["model"], "mode": ""},
        "task_query": {"path": {}, "params": {}, "json": task_json, "data": {}, "file": {}},
        "custom_data": {},
    }

    try:
        # 429（并发限制）单独重试：另一个任务还在生成时，等待而非立即失败。
        # 本地信号量已挡住本进程的并发，429 主要来自「其它进程/会话的任务」。
        deadline = time.time() + _LIGHTAI_429_MAX_WAIT
        attempt = 0
        while True:
            attempt += 1
            try:
                result = await asyncio.get_event_loop().run_in_executor(
                    None, lambda: _lightai_post("/api/lightai/create_async_task", payload)
                )
                task_id = (result.get("task_id") or result.get("taskId") or
                           result.get("data", {}).get("task_id") or
                           result.get("data", {}).get("taskId", ""))
                logger.info("LightAI 任务已提交: %s (engine=%s)", task_id, engine)
                return task_id or None
            except urllib.error.HTTPError as e:
                if e.code == 429 and time.time() < deadline:
                    body = ""
                    try:
                        body = e.read().decode("utf-8", errors="replace")[:80]
                    except (OSError, UnicodeError):
                        pass
                    logger.warning(
                        "LightAI 429 并发限制（第 %d 次），%.0fs 后重试: %s",
                        attempt, _LIGHTAI_429_INTERVAL, body,
                    )
                    await asyncio.sleep(_LIGHTAI_429_INTERVAL)
                    continue
                if e.code in (401, 403):
                    raise LightAIAuthError(f"LightAI 鉴权失败: HTTP {e.code}（Key 无效或已过期）")
                if req.get("_ticket_dispatch") and (e.code == 429 or e.code == 408 or e.code >= 500):
                    raise LightAISubmissionInterrupted("busy" if e.code == 429 else "unknown")
                logger.warning("LightAI 创建任务失败: HTTP %s", e.code)
                return None
            except Exception as e:
                if req.get("_ticket_dispatch") and isinstance(e,(OSError,TimeoutError)):
                    import socket
                    reason = getattr(e,"reason",e)
                    raise LightAISubmissionInterrupted("offline" if isinstance(reason,(socket.gaierror,ConnectionRefusedError)) else "unknown") from e
                logger.warning("LightAI 创建任务失败: %s", e)
                return None
    except (LightAIAuthError,LightAISubmissionInterrupted):
        raise
    except Exception as e:
        logger.warning("LightAI 创建任务失败: %s", e)
        return None


async def _create_and_poll(req: dict) -> tuple:
    """在并发信号量内完成 create + poll，返回 (task_id, url)。

    这是生图的统一入口：GenImageAction（skill 链）和 process_image_request
    （异步队列）都走这里。信号量把「提交 → 轮询直到出图」整段串行化，
    超出 LIGHTAI_MAX_CONCURRENT 的调用在此排队等待，而不是撞 429。
    """
    async with _lightai_sem():
        task_id = await _create_lightai_task(req)
        if not task_id:
            return None, None
        engine = req.get("engine") or settings.LIGHTAI_IMAGE_ENGINE
        url = (await _poll_lightai_task(task_id, engine, ticket_dispatch=True) if req.get("_ticket_dispatch")
               else await _poll_lightai_task(task_id, engine))
        return task_id, url


async def _poll_lightai_task(task_id: str, engine: str, *, ticket_dispatch=False) -> Optional[str]:
    """轮询任务直到完成，返回第一张图片 URL"""
    cfg = _ENGINE_CONFIG.get(engine, _ENGINE_CONFIG["gemini"])
    interval = cfg["poll_interval"]
    max_wait = cfg["max_wait"]
    elapsed = 0

    await asyncio.sleep(interval)
    elapsed += interval

    while elapsed <= max_wait:
        try:
            result = await asyncio.get_event_loop().run_in_executor(
                None, lambda: _lightai_get(f"/api/lightai/get_task_status/{task_id}")
            )
            status = result.get("status")
            logger.debug("LightAI poll task=%s status=%s", task_id, status)

            if status == 2:  # 成功
                urls = _extract_image_urls(result)
                return urls[0] if urls else None

            if status is not None and (status < 0 or status >= 3):
                logger.warning("LightAI 任务失败: task=%s msg=%s", task_id, result.get("message", ""))
                return None

        except Exception as e:
            if ticket_dispatch and isinstance(e,urllib.error.HTTPError) and e.code in (401,403):
                raise LightAISubmissionInterrupted("unknown",task_id) from e
            logger.warning("LightAI 轮询异常: %s", e)

        await asyncio.sleep(interval)
        elapsed += interval

    logger.warning("LightAI 任务超时: task=%s", task_id)
    if ticket_dispatch:
        raise LightAISubmissionInterrupted("unknown",task_id)
    return None


async def _download_image(url: str, save_dir: Path, filename: str) -> Optional[str]:
    """下载图片到资产库目录，返回相对路径"""
    save_dir.mkdir(parents=True, exist_ok=True)
    save_path = save_dir / filename

    def _do_download():
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60, context=_SSL_CTX) as resp:
            data = resp.read()
        save_path.write_bytes(data)

    try:
        await asyncio.get_event_loop().run_in_executor(None, _do_download)
        return str(save_path)
    except Exception as e:
        logger.warning("下载图片失败 %s: %s", url, e)
        return None


async def _generate_ascii_fallback(prompt: str) -> str:
    """调用 LLM 生成 ASCII 图作为兜底"""
    try:
        resp = await default_model_client().generate(
            f"用 ASCII 艺术画出以下描述，20行以内，不要加解释：{prompt[:100]}"
        )
        return resp[:500]
    except Exception:
        return f"[ASCII Art: {prompt[:50]}]"


async def _notify_auth_error(req: dict) -> None:
    """LightAI 鉴权失败 / 未配置 Key → 推 SSE 让前端弹「更新 Key」面板（防抖）。"""
    global _auth_notify_ts
    now = time.time()
    if now - _auth_notify_ts < _AUTH_NOTIFY_INTERVAL:
        return  # 60s 内已提醒过，不重复打扰
    _auth_notify_ts = now
    try:
        message = "LightAI 生图 Key 失效或未配置，图片生成失败。请更新 Key。"
        project_id = (req or {}).get("project_id") or ""
        if project_id:
            await events.event_manager.publish_to_project(project_id, "lightai_auth_error", {
                "message": message,
                "request_id": (req or {}).get("id", ""),
            })
        else:
            await events.event_manager.publish_to_project("__global__", "lightai_auth_error", {
                "message": message,
            })
        logger.info("已推送 lightai_auth_error 提醒（project=%s）", project_id or "__global__")
    except Exception as e:
        logger.warning("推送 lightai_auth_error 失败: %s", e)


async def process_image_request(req_id: str) -> None:
    """处理单个图片请求的完整流程"""
    req = await db.fetch_one("SELECT * FROM image_requests WHERE id = ?", (req_id,))
    if not req:
        return

    logger.info("开始处理图片请求: %s (prompt: %s...)", req_id, req["prompt"][:30])

    # 标记处理中
    await db.update("image_requests", {"status": "processing", "updated_at": now_iso()}, "id = ?", (req_id,))
    with best_effort("image task running"):
        from ai_gen_tasks import update_by_external
        await update_by_external(req_id, status="running")

    # 检查 API Key
    if not settings.LIGHTAI_API_KEY:
        logger.warning("LIGHTAI_API_KEY 未配置，使用 ASCII 兜底: %s", req_id)
        await _notify_auth_error(req)
        await _finish_with_ascii(req)
        return

    # 提交任务 + 轮询（信号量串行化 + 429 等待重试）
    try:
        task_id, image_url = await _create_and_poll(dict(req))
    except LightAIAuthError as e:
        logger.warning("LightAI 鉴权失败，提醒用户更新 Key: %s", e)
        await _notify_auth_error(req)
        await _finish_with_ascii(req)
        return
    if not task_id:
        await _finish_with_ascii(req)
        return

    # 记录 task_id
    await db.update("image_requests", {"lightai_task_id": task_id, "updated_at": now_iso()}, "id = ?", (req_id,))

    if not image_url:
        await _finish_with_ascii(req)
        return

    # 下载图片。会话生图登记为临时素材，不进全局 art_assets。
    art_assets_path = Path(settings.ART_ASSETS_LOCAL_PATH) if settings.ART_ASSETS_LOCAL_PATH else None
    result_path = None
    is_chat = (req.get("requester") or "") == "chat"
    ext = "png" if "png" in (image_url or "") else "jpg"
    filename = f"{req_id}.{ext}"
    if is_chat:
        from config import DATA_DIR
        sid = req.get("session_id") or "default"
        save_dir = DATA_DIR / "session_materials" / sid
        result_path = await _download_image(image_url, save_dir, filename)
        if result_path:
            try:
                from materials.registry import material_registry
                await material_registry.attach(
                    session_id=sid,
                    project_id=req.get("project_id") or None,
                    name=filename,
                    origin="generated",
                    src_path=result_path,
                    mime=f"image/{ext}",
                    message_id=req.get("message_id"),
                    metadata={"image_request_id": req_id, "prompt": req.get("prompt", "")[:200]},
                )
            except Exception as e:
                logger.warning("登记会话生图失败: %s", e)
    elif art_assets_path and art_assets_path.exists():
        save_dir = art_assets_path / "2d" / "generated"
        result_path = await _download_image(image_url, save_dir, filename)
        if result_path:
            await _store_generated_image(req_id, dict(req), result_path, image_url)

    # 替换文档占位符
    if req.get("callback_doc") and req.get("callback_tag") and req.get("project_id"):
        await _replace_placeholder(req, result_path or image_url)

    # 回填 ArtistAgent 的占位图（二进制覆盖）
    if req.get("callback_media_path"):
        await _backfill_media(dict(req), result_path or "", image_url or "")

    # 更新状态
    await db.update("image_requests", {
        "status": "done",
        "result_url": image_url,
        "result_path": result_path or "",
        "updated_at": now_iso(),
    }, "id = ?", (req_id,))
    with best_effort("image task done"):
        from ai_gen_tasks import update_by_external
        await update_by_external(req_id, status="done",
                                 result_url=image_url, result_path=result_path or "")

    # 推送 SSE
    with best_effort("image_generated"):
        if req.get("project_id"):
            await events.event_manager.publish_to_project(req["project_id"], "image_generated", {
                "request_id": req_id,
                "callback_tag": req.get("callback_tag", ""),
                "result_url": image_url,
                "result_path": result_path or "",
            })

    logger.info("图片生成完成: %s → %s", req_id, result_path or image_url[:60])

    # 若 result_path 有效且项目是 UE 项目，尝试自动导入
    if result_path and req.get("project_id"):
        asyncio.create_task(_maybe_import_to_ue(req_id, dict(req), result_path))


async def _maybe_import_to_ue(req_id: str, req: dict, result_path: str) -> None:
    """
    图片生成完成后，检测 UE Editor 是否在线；若是，自动导入到 /Game/Textures/AI。
    失败时静默忽略，不影响主流程。
    """
    try:
        project_id = req.get("project_id", "")
        if not project_id:
            return

        # 检查项目是否为 UE 项目（有 uproject_path 字段）
        proj = await db.fetch_one(
            "SELECT uproject_path FROM projects WHERE id = ?", (project_id,)
        )
        if not proj or not proj.get("uproject_path"):
            return  # 非 UE 项目，跳过

        # 用 TCP socket 探活 UCP 9876 端口，不 spawn subprocess，快速不阻塞
        if not await probe_ucp(timeout=2.0):
            logger.debug("UE Editor 离线（UCP 9876 不可达），跳过自动导入: project=%s", project_id)
            return

        # 执行导入
        result = await import_asset(
            asset_id=req_id,
            project_id=project_id,
            ue_dest_path="/Game/Textures/AI",
        )
        logger.info("UE 自动导入: asset=%s result=%s", req_id, result.get("message", ""))

        # 推 SSE 通知前端
        await events.event_manager.publish_to_project(project_id, "ue_asset_imported", {
            "asset_id": req_id,
            "ue_path": result.get("ue_path", ""),
            "success": result.get("success", False),
            "message": result.get("message", ""),
            "local_path": result.get("local_path", result_path),
        })
    except Exception as e:
        logger.debug("UE 自动导入检测失败（已忽略）: %s", e)


async def _finish_with_ascii(req: dict) -> None:
    """ASCII 兜底 + 替换占位符"""
    ascii_art = await _generate_ascii_fallback(req.get("prompt", ""))
    if req.get("callback_doc") and req.get("project_id"):
        await _replace_placeholder(req, ascii_art, is_ascii=True)
    await db.update("image_requests", {
        "status": "ascii_fallback",
        "result_path": "(ascii)",
        "updated_at": now_iso(),
    }, "id = ?", (req["id"],))
    with best_effort("image task fallback"):
        from ai_gen_tasks import update_by_external
        await update_by_external(req["id"], status="failed", error="ascii_fallback 兜底",
                                 result_path="(ascii)")


async def _replace_placeholder(req: dict, content: str, is_ascii: bool = False) -> None:
    """在项目 Git 仓库的文档中替换 [IMG_PENDING:id] 占位符"""
    tok = None
    try:
        from checkpoint import push_checkpoint_context, pop_checkpoint_context
        project_id = req["project_id"]
        doc_path   = req["callback_doc"]
        tag        = req["callback_tag"]

        if not git_manager.git_manager._repo_path(project_id).is_dir():
            return

        # 和 CI 调度器同理：这里没有工单（图片请求是项目级异步任务），
        # 但 project_id 知道，不设的话下面 read_file / write_file 发出去的
        # git 命令记录会连项目都归不上。
        tok = push_checkpoint_context(project_id=project_id, agent_type="ImageProcessor",
                                     action="replace_placeholder")

        doc_path = git_manager.git_manager.delivery_path(project_id, doc_path)
        file_content = await git_manager.git_manager.get_file_content(project_id, doc_path)
        if not file_content or tag not in file_content:
            return

        if is_ascii:
            replacement = f"\n```\n{content}\n```\n"
        else:
            replacement = f"\n![AI生成图片]({content})\n"

        new_content = file_content.replace(tag, replacement)
        from git_policy import project_policy
        await git_manager.git_manager.deliver(project_id, {doc_path:new_content}, f"[ImageAgent] 图片生成完成: {req['id']}",
                                              author="ImageAgent", policy=await project_policy(db, project_id))
        logger.info("占位符替换完成: %s in %s", tag, doc_path)
    except Exception as e:
        logger.warning("替换占位符失败: %s", e)
    finally:
        if tok is not None:
            from checkpoint import pop_checkpoint_context
            pop_checkpoint_context(tok)


async def _backfill_media(req: dict, result_path: str, image_url: str) -> None:
    """生图完成后，把真图覆盖到 ArtistAgent 预先写出的占位图文件。

    占位图路径在投递时由 generate_assets 写入 callback_media_path。覆盖后
    asset_manifest.yaml 里的 path 不用改，前端按同一路径渲染的缩略图即为真图。
    这里不能用 _replace_placeholder：那是往文档里塞 markdown 文本标签，
    YAML 会被撑坏，而占位图是二进制文件。
    """
    rel = req.get("callback_media_path") or ""
    project_id = req.get("project_id") or ""
    if not rel or not project_id:
        return
    tok = None
    try:
        from checkpoint import push_checkpoint_context, pop_checkpoint_context
        if not git_manager.git_manager._repo_path(project_id).is_dir():
            return

        src = result_path
        if not src and image_url:
            # 未配置资产库目录时 process_image_request 不会落盘，这里临时下载一份
            from config import DATA_DIR
            src = await _download_image(image_url, DATA_DIR / "image_backfill",
                                        f"{req.get('id', 'img')}.png")
        if not src or not Path(src).is_file():
            logger.warning("回填跳过：无可用本地图片 (req=%s)", req.get("id"))
            return

        tok = push_checkpoint_context(project_id=project_id, agent_type="ImageProcessor",
                                     action="backfill_media")
        dest = git_manager.git_manager._repo_path(project_id) / rel
        from git_policy import project_policy
        await git_manager.git_manager.deliver(project_id, {}, f"[ImageAgent] AI 生图回填: {rel}", media={rel:Path(src).read_bytes()},
                                              author="ImageAgent", policy=await project_policy(db, project_id))
        logger.info("占位图已回填为真图: %s (%d bytes)", rel, dest.stat().st_size)
    except Exception as e:
        logger.warning("回填占位图失败: %s", e)
    finally:
        if tok is not None:
            from checkpoint import pop_checkpoint_context
            pop_checkpoint_context(tok)


# ── 后台轮询调度器 ─────────────────────────────────────────

async def image_processor_loop(interval: int = 10) -> None:
    """后台循环：每 interval 秒扫描 pending 请求并处理"""
    logger.info("🖼️ 图片处理调度器已启动（轮询间隔 %ds）", interval)
    while True:
        try:
            pending = await db.fetch_all(
                "SELECT id FROM image_requests WHERE status = 'pending' ORDER BY created_at LIMIT 3",
                ()
            )
            for row in pending:
                asyncio.create_task(process_image_request(row["id"]))
        except Exception as e:
            logger.warning("图片处理调度异常: %s", e)
        await asyncio.sleep(interval)


async def _store_generated_image(req_id: str, req: dict, file_path: str, source_url: str) -> None:
    """将 AI 生成的图片写入 art_assets 表和 manifest.json"""
    try:
        prompt = req.get("prompt", "")[:80]
        style = req.get("style", "illustration") or "illustration"
        rel_path = file_path.replace(str(settings.ART_ASSETS_LOCAL_PATH), "").lstrip("/\\").replace("\\", "/")
        ext = rel_path.split(".")[-1].lower() if "." in rel_path else "jpg"
        tags = _json.dumps(["ai_generated", style] + prompt.split()[:3], ensure_ascii=False)

        await db.execute("""
            INSERT INTO art_assets
            (id, name, description, tags, type, style, format, width, height,
             file_path, source, source_ref, source_url, project_scope, used_count, added_at)
            VALUES (?,?,?,?,?,?,?,0,0,?,'ai_generated',?,?,'global',0,?)
            ON CONFLICT(id) DO UPDATE SET file_path=excluded.file_path
        """, (req_id, prompt, prompt, tags, style, style, ext,
              rel_path, f"lightai:{req_id}", source_url, now_iso()))

        # 更新 manifest.json
        base = Path(settings.ART_ASSETS_LOCAL_PATH)
        mf = base / "manifest.json"
        if mf.exists():
            data = _json.loads(mf.read_text(encoding="utf-8"))
            assets = data.get("assets", [])
            if not any(a["id"] == req_id for a in assets):
                assets.append({
                    "id": req_id, "name": prompt, "path": rel_path,
                    "type": style, "style": "ai_generated", "format": ext,
                    "tags": ["ai_generated", style], "source": "ai_generated",
                    "source_ref": f"lightai:{req_id}", "source_url": source_url,
                    "added_at": now_iso(), "used_count": 0,
                })
                data["assets"] = assets
                mf.write_text(_json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

        logger.info("AI生图已入库: %s → %s", req_id, rel_path)
    except Exception as e:
        logger.warning("AI生图入库失败: %s", e)


# ── 公开的请求接口 ────────────────────────────────────────

async def request_image(
    prompt: str,
    project_id: str = "",
    ticket_id: str = "",
    requester: str = "ArtAgent",
    engine: str = "",
    style: str = "",
    aspect_ratio: str = "1:1",
    image_size: str = "2K",
    callback_doc: str = "",
    callback_tag: str = "",
    callback_media_path: str = "",
    session_id: str = "",
    message_id: str = "",
    *, confirm_card: bool = False,
) -> str:
    """提交图片生成请求，返回占位符标签 [IMG_PENDING:id]"""
    req_id = generate_id("IMG")
    tag = f"[IMG_PENDING:{req_id}]"

    tag, queued = await image_requests.enqueue(db, {
        "id": req_id,
        "project_id": project_id,
        "ticket_id": ticket_id,
        "requester": requester,
        "prompt": prompt,
        "engine": engine or settings.LIGHTAI_IMAGE_ENGINE,
        "style": style,
        "aspect_ratio": aspect_ratio,
        "image_size": image_size,
        "callback_doc": callback_doc,
        "callback_tag": tag,
        "callback_media_path": callback_media_path,
        "status": "pending",
        "session_id": session_id or None,
        "message_id": message_id or None,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }, confirm_card=confirm_card)
    if not queued:
        return tag

    # 统一 AI 任务记录（waiting）；失败静默降级，不影响入队
    with best_effort("image task waiting"):
        from ai_gen_tasks import record_task
        await record_task(
            kind="image", provider="lightai", status="waiting",
            prompt=prompt, engine=engine or settings.LIGHTAI_IMAGE_ENGINE,
            project_id=project_id, ticket_id=ticket_id,
            session_id=session_id, message_id=message_id,
            source="image_requests", external_task_id=req_id,
        )

    logger.info("图片请求已入队: %s (%s...)", req_id, prompt[:30])
    return tag
