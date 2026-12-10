"""单段视频生成。阻塞到下载完成；无 Key 时 env_missing，不写空文件。"""
from __future__ import annotations

from optional_effects import best_effort
import asyncio
import config
import logging
import re
import runtime_facade
from pathlib import Path
from typing import Any, Dict, Optional

from actions.base import ActionBase, ActionResult
from plugins.director import h3_video
from plugins.director.work_package import find_existing_slug, package_dir

logger = logging.getLogger("plugins.director.gen_video")

_SAFE_NAME = re.compile(r"^(片段\d{2}|clip\d{2}|[A-Za-z0-9_.-]+)\.mp4$")
_ASPECT = ("16:9", "9:16", "1:1")
# 后端真源只有一份：plugins/director/backends.py::ALLOWED_BACKENDS
# （由系统公共层 cloud_video.ALLOWED_PROVIDERS + 本插件 CLI 后端组成）。
# 此前本文件另定义过一份重复的后端字面量（含 jimeng），现已消除。
from plugins.director.backends import ALLOWED_BACKENDS as _BACKENDS
_ENGINES = ("kling", "jimeng", "keling")


async def _dir_record(provider: str, prompt: str, context: Dict[str, Any], engine: str = "") -> str:
    """记一条 director 私有生视频任务（CLI 后端 / LightAI 直连）为 running。

    H3 分支（_run_minimax_h3 → cloud_video.generate_video_with_provider）已统一记录，
    这里只覆盖不走 dispatch 的两条路径，避免双重计数。
    """
    try:
        from ai_gen_tasks import record_task
        return await record_task(
            kind="video", provider=provider, status="running",
            prompt=prompt, engine=engine, source="director",
            project_id=str(context.get("project_id") or ""),
            ticket_id=str(context.get("ticket_id") or ""),
        )
    except Exception:
        return ""


async def _dir_finish(aigen_id: str, status: str, **fields) -> None:
    if not aigen_id:
        return
    with best_effort("director video task completion"):
        from ai_gen_tasks import update_task
        await update_task(aigen_id, status=status, **fields)


class GenVideoAction(ActionBase):
    available_for_traits = {"any_of": ["category:video", "pipeline:video"]}

    @property
    def name(self) -> str:
        return "gen_video"

    @property
    def description(self) -> str:
        return (
            "生成一段视频并下载到 works/<slug>/video/。"
            "会阻塞直到下载完成，不要为同一段重复调用。"
            "缺 API Key 或 CLI 时失败，不要改讲稿。"
        )

    def tool_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string"},
                    "filename": {"type": "string", "description": "如 片段01.mp4"},
                    "duration": {"type": "integer", "description": "秒，默认 15，最大 15"},
                    "aspect_ratio": {"type": "string", "enum": list(h3_video.RATIOS),
                                     "description": "4:3、3:4 和 21:9 仅 H3 可选"},
                    "resolution": {"type": "string", "description": "默认 720p；H3 的中档实际为 768p"},
                    "backend": {"type": "string", "enum": list(_BACKENDS),
                                "description": "沿用简报或显式选择后端；MiniMax H3 用 minimax_h3，不传 engine"},
                    "engine": {"type": "string", "description": "lightai 时 kling 或 jimeng"},
                    "allow_cost_unlock": {"type": "boolean", "description": "Drama 偏离 720p 需用户二次确认"},
                    "libtv_project": {"type": "string"},
                    "session": {"type": "string", "description": "dreamina session id"},
                    "work_slug": {"type": "string"},
                    "mode": {"type": "string", "description": "作品 Mode，通常沿用简报。H3 任务类型按素材选择"},
                    "ref_images": {"type": "array", "items": {"type": "string"}},
                    "ref_audio": {"type": "array", "items": {"type": "string"}},
                    "first_frame": {"type": "string"},
                    "last_frame": {"type": "string"},
                    "sound": {"type": "boolean", "description": "LightAI 音频开关；H3 不传，多参考音频用 ref_audio"},
                },
                "required": ["prompt", "filename"],
            },
        }

    @staticmethod
    def _safe_filename(raw: str) -> Optional[str]:
        name = (raw or "").strip()
        if not name or "/" in name or "\\" in name or ".." in name:
            return None
        if not _SAFE_NAME.match(name):
            return None
        return name

    def _out_dir(self, context: Dict[str, Any]) -> Optional[Path]:
        repo = str(context.get("repo_path") or "")
        if not repo:
            return None
        slug = str(context.get("work_slug") or context.get("slug") or "")
        slug = slug or find_existing_slug(repo) or ""
        if not slug:
            return None
        video = package_dir(repo, slug) / "video"
        video.mkdir(parents=True, exist_ok=True)
        return video

    @staticmethod
    async def _trace(context: Dict[str, Any], command: str, cwd: str, status: str) -> str:
        try:
            from command_log import record_traced_command
            return await record_traced_command(
                source="director",
                tool="gen_video",
                command=command,
                cwd=cwd,
                status=status,
                ticket_id=str(context.get("ticket_id") or ""),
                requirement_id=str(context.get("requirement_id") or ""),
                project_id=str(context.get("project_id") or ""),
                agent_type=str(context.get("agent_type") or "SkillAgent"),
            )
        except Exception as e:
            logger.debug("record_traced_command 跳过: %s", e)
            return ""

    @staticmethod
    def _local_media(raw: str, repo: str) -> str:
        s = str(raw or "").strip()
        if not s or s.startswith("http://") or s.startswith("https://"):
            return ""
        p = Path(s)
        if p.is_file():
            return str(p)
        if repo:
            cand = Path(repo) / s.replace("\\", "/")
            if cand.is_file():
                return str(cand)
        return ""

    async def _run_cli_backend(
        self,
        context: Dict[str, Any],
        *,
        dest: Path,
        out_dir: Path,
        filename: str,
        prompt: str,
        duration: int,
        ratio: str,
        resolution: str,
        backend: str,
        command: str,
        probe,
    ) -> ActionResult:
        if not probe.available:
            task_id = await self._trace(context, probe.command or command, str(out_dir), "error")
            return ActionResult(
                success=False,
                error=probe.hint or f"后端 {backend} 不可用",
                data={
                    "env_missing": True,
                    "backend": backend,
                    "command": probe.command or command,
                    "task_id": task_id,
                },
            )

        repo = str(context.get("repo_path") or "")
        from plugins.director.lightai_video import _as_list
        images, missing = [], []
        for raw in _as_list(context.get("ref_images")):
            loc = self._local_media(raw, repo)
            if loc:
                images.append(loc)
            elif raw:
                missing.append(raw)
        first = self._local_media(str(context.get("first_frame") or ""), repo)
        if first:
            images.insert(0, first)
        audios = []
        for raw in _as_list(context.get("ref_audio")):
            loc = self._local_media(raw, repo)
            if loc:
                audios.append(loc)
            elif raw:
                missing.append(raw)
        if missing:
            task_id = await self._trace(context, command, str(out_dir), "error")
            return ActionResult(
                success=False,
                error=("CLI 后端只接受本地参考文件，无法解析："
                       + ", ".join(missing[:6])
                       + "。停止，不改打 LightAI。"),
                data={"backend": backend, "command": command, "task_id": task_id},
            )

        aigen_id = await _dir_record(backend, prompt, context)
        if backend == "libtv":
            from plugins.director.cli_video import generate_libtv
            ok, data, err = await generate_libtv(
                dest=dest,
                prompt=prompt,
                project_uuid=str(
                    context.get("libtv_project") or context.get("project_uuid") or ""
                ),
            )
        else:
            from plugins.director.cli_video import generate_dreamina
            ok, data, err = await generate_dreamina(
                dest=dest,
                prompt=prompt,
                duration=duration,
                ratio=ratio,
                resolution=resolution,
                ref_images=images,
                ref_audio=audios,
                session=str(context.get("session") or ""),
                model=str(context.get("model") or "seedance2.0fast"),
            )
        await _dir_finish(aigen_id, "done" if ok else "failed",
                          error="" if ok else str(err or "CLI 生成失败")[:400],
                          result_path=str(dest) if ok else "")

        data = dict(data or {})
        data.setdefault("command", command)
        data.setdefault("backend", backend)
        data["filename"] = filename
        status = "success" if ok else "error"
        traced = await self._trace(context, str(data.get("command") or command), str(out_dir), status)
        data["task_id"] = data.get("task_id") or traced
        if not ok:
            data.setdefault("env_missing", bool(data.get("env_missing")))
            return ActionResult(success=False, error=err or f"{backend} 生成失败", data=data)

        rel = ""
        try:
            rel = str(dest.relative_to(Path(repo))) if repo else str(dest)
        except ValueError:
            rel = str(dest)
        data["path"] = str(dest)
        data["rel_path"] = rel.replace("\\", "/")
        data["bytes"] = dest.stat().st_size
        return ActionResult(success=True, data=data, message=f"已生成 {filename}（{dest.stat().st_size} bytes）")

    async def _run_minimax_h3(
        self,
        context: Dict[str, Any],
        *,
        dest: Path,
        out_dir: Path,
        filename: str,
        prompt: str,
        duration: int,
        ratio: str,
        resolution: str,
        backend: str,
        command: str,
        probe,
    ) -> ActionResult:
        """按 H3 协议构造文件与任务名，再交给公共层提交、轮询和下载。"""
        if not probe.available:
            task_id = await self._trace(context, probe.command or command, str(out_dir), "error")
            return ActionResult(
                success=False,
                error=probe.hint or f"云端后端 {backend} 不可用",
                data={
                    "env_missing": True,
                    "backend": backend,
                    "command": probe.command or command,
                    "task_id": task_id,
                },
            )

        from cloud_video import CloudVideoError, CloudVideoUnavailable
        from cloud_video import client as cloud_client

        try:
            req = h3_video.build_request(context, duration=duration, ratio=ratio, resolution=resolution)
            command += f" task_name={req['task_name']}"
            result = await cloud_client.generate_video_with_provider(
                backend, prompt=prompt, dest=dest, **req,
                project_id=str(context.get("project_id") or ""),
                ticket_id=str(context.get("ticket_id") or ""),
            )
        except CloudVideoUnavailable as e:
            task_id = await self._trace(context, command, str(out_dir), "error")
            return ActionResult(
                success=False, error=str(e),
                data={"env_missing": True, "backend": backend,
                      "command": command, "task_id": task_id},
            )
        except CloudVideoError as e:
            task_id = await self._trace(context, command, str(out_dir), "error")
            return ActionResult(
                success=False, error=str(e),
                data={"env_missing": False, "backend": backend,
                      "command": command, "task_id": task_id},
            )

        task_id = await self._trace(context, command, str(out_dir), "success")
        repo = str(context.get("repo_path") or "")
        rel = ""
        try:
            rel = str(dest.relative_to(Path(repo))) if repo else str(dest)
        except ValueError:
            rel = str(dest)
        return ActionResult(
            success=True,
            data={
                "path": str(dest),
                "rel_path": rel.replace("\\", "/"),
                "filename": filename,
                "task_id": task_id,
                "backend": backend,
                "provider": result.get("provider", backend),
                "task_name": req["task_name"],
                "native_resolution": resolution,
                "vc_task_id": result.get("task_id", ""),
                "external_task_id": result.get("task_id", ""),
                "command": command,
                "url": result.get("url", ""),
                "bytes": result.get("bytes") or dest.stat().st_size,
                "downloaded": bool(result.get("downloaded")),
            },
            message=f"已生成 {filename}（云端 {backend}）",
        )

    async def _run_lightai(self, context, *, dest, out_dir, filename, prompt, duration,
                           ratio, resolution, engine, command):
        # 插件动作（L3）不能静态导入 services（L1，跨层律）：经门面取模块对象
        lightai_pause = runtime_facade.lightai_pause()
        if not config.settings.LIGHTAI_API_KEY:
            await lightai_pause.stop(context, "missing")
            task_id = await self._trace(context, command, str(out_dir), "error")
            return ActionResult(
                success=False,
                error="LIGHTAI_API_KEY 未配置，无法生视频",
                data={"env_missing": True, "command": command, "task_id": task_id},
            )

        from plugins.director.lightai_video import (
            _as_list,
            create_and_poll_video,
            download_url,
            resolve_media_url,
        )

        repo = str(context.get("repo_path") or "")
        ref_images = []
        for raw in _as_list(context.get("ref_images")):
            url = await resolve_media_url(raw, repo)
            if url:
                ref_images.append(url)
        first = await resolve_media_url(str(context.get("first_frame") or ""), repo)
        last = await resolve_media_url(str(context.get("last_frame") or ""), repo)
        audios = _as_list(context.get("ref_audio"))
        ref_audio = await resolve_media_url(audios[0], repo) if audios else ""
        sound = context.get("sound")
        if sound is None:
            sound = bool(ref_audio)

        req = {
            "prompt": prompt,
            "duration": duration,
            "aspect_ratio": ratio,
            "resolution": resolution,
            "engine": engine,
            "ref_images": ref_images,
            "first_frame": first,
            "last_frame": last,
            "ref_audio": ref_audio,
            "sound": bool(sound),
        }
        logger.info("🎬 gen_video 开始 engine=%s file=%s prompt=%.60s", engine, filename, prompt)
        aigen_id = await _dir_record("lightai", prompt, context, engine=engine)
        async def remember_submission(remote_id):
            if aigen_id:
                from ai_gen_tasks import update_task
                await update_task(aigen_id, external_task_id=remote_id)

        try:
            task_id, url, err = await create_and_poll_video(req, on_submitted=remember_submission)
            if task_id and url:
                ok, dl_err = await download_url(url, dest)
        except (asyncio.CancelledError, Exception):
            await _dir_finish(aigen_id, "tracking_lost", error="本地视频跟踪中断，未确认云端最终结果。")
            raise
        if not task_id or not url:
            cause = lightai_pause.creation_reason(err) if not task_id else (
                "unknown" if err and err.startswith(("LightAI 视频任务超时","LightAI 状态查询中断")) else None)
            await _dir_finish(aigen_id, "tracking_lost" if cause=="unknown" else "failed",
                              error=str(err or "LightAI 视频生成失败")[:400])
            if cause:
                await lightai_pause.stop(context,cause,job_id=aigen_id)
            traced = await self._trace(context, command, str(out_dir), "error")
            return ActionResult(
                success=False,
                error=err or "LightAI 视频生成失败",
                data={
                    "env_missing": False,
                    "backend": "lightai",
                    "engine": engine,
                    "command": command,
                    "task_id": task_id or traced,
                    "planned_path": str(dest),
                },
            )

        if not ok:
            await _dir_finish(aigen_id, "failed", error=str(dl_err or "下载失败")[:400],
                              result_url=url)
            traced = await self._trace(context, command, str(out_dir), "error")
            return ActionResult(
                success=False,
                error=dl_err or "下载失败",
                data={
                    "env_missing": False,
                    "backend": "lightai",
                    "command": command,
                    "task_id": task_id or traced,
                    "url": url,
                    "planned_path": str(dest),
                },
            )

        await _dir_finish(aigen_id, "done", external_task_id=str(task_id or ""),
                          result_url=url, result_path=str(dest))
        traced = await self._trace(context, command, str(out_dir), "success")
        rel = ""
        try:
            rel = str(dest.relative_to(Path(repo))) if repo else str(dest)
        except ValueError:
            rel = str(dest)
        pid = str(context.get("project_id") or "")
        public_url = (
            f"/api/projects/{pid}/git/file-raw?path={rel.replace(chr(92), '/')}"
            if pid and rel else ""
        )
        return ActionResult(
            success=True,
            data={
                "path": str(dest),
                "rel_path": rel.replace("\\", "/"),
                "filename": filename,
                "task_id": task_id or traced,
                "backend": "lightai",
                "engine": engine,
                "model": "kling-v3" if engine != "jimeng" else "doubao-seedance-1-5-pro-251215",
                "command": command,
                "url": url,
                "public_url": public_url,
                "bytes": dest.stat().st_size,
            },
            message=f"已生成 {filename}（{dest.stat().st_size} bytes）",
        )

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        dispatch_stopped = runtime_facade.lightai_pause().dispatch_stopped
        if await dispatch_stopped(context):
            return ActionResult(success=False, error="本次派单已停止，不能提交视频")
        stage = context.get("skill_id") or (context.get("sop_config") or {}).get("skill_id")
        if stage in ("director-clip-trial", "director-batch-gen") and context.get("ticket_id"):
            from database import db
            row = await db.fetch_one("SELECT status FROM tickets WHERE project_id=? AND id=?",
                                     (context.get("project_id"), context["ticket_id"]))
            expected = str(stage).replace("-", "_") + "_in_progress"
            if not row or row["status"] != expected:
                return ActionResult(success=False, error="工单已离开本次生成阶段，停止提交视频。")
        prompt = str(context.get("prompt") or "").strip()
        if not prompt:
            return ActionResult(success=False, error="prompt 不能为空")
        filename = self._safe_filename(str(context.get("filename") or ""))
        if not filename:
            return ActionResult(
                success=False,
                error=(f"filename 非法: {context.get('filename')!r}。"
                       "只能是不含路径的 mp4，如 片段01.mp4"),
            )
        if stage in ("director-clip-trial", "director-batch-gen"):
            from video_clip_plan import load_ticket_plan
            try:
                plan = load_ticket_plan(context.get("repo_path"), context.get("work_slug") or context.get("slug"),
                                        context.get("ticket_id"), context.get("project_id"))
                number = plan.number(filename)
                if (stage == "director-clip-trial") != (number == 1):
                    raise ValueError("试片阶段只生成片段01，批量阶段只生成后续片段。")
                reuse_before_generation = runtime_facade.trial_reuse().reuse_before_generation
                saved_output = runtime_facade.lightai_pause().saved_output
                saved = await saved_output(context,plan.folder/"video"/filename,"video")
                if saved:
                    return ActionResult(success=True,data={"reused":True,"filename":filename},
                                        message=f"保留本工单已生成的 {filename}")
                prior = await reuse_before_generation(db, plan, context.get("project_id"), context.get("ticket_id"), filename)
                if prior:
                    return ActionResult(success=True, data=prior, message=f"已复用 {filename}，未提交生成")
                if saved is False:
                    raise ValueError(f"{filename} 已存在但没有本单成功记录，保留文件等待核对")
                context = {**context, "work_slug": plan.folder.name}
            except (ValueError, OSError, RuntimeError) as exc:
                return ActionResult(success=False, error=str(exc), data={"invalid_clip_plan": True})
        from plugins.director.backends import (
            ALLOWED_BACKENDS,
            VideoBriefError,
            apply_cost_lock,
            probe_backend,
            resolve_backend,
        )

        try:
            backend, backend_src = resolve_backend(context)
        except VideoBriefError as exc:
            return ActionResult(success=False, error=str(exc), data={"invalid_brief": True})
        if backend not in ALLOWED_BACKENDS:
            return ActionResult(
                success=False,
                error=(f"未知后端 {backend!r}（来源 {backend_src}）。"
                       f"允许：{', '.join(ALLOWED_BACKENDS)}。不会改打 lightai。"),
                data={"env_missing": False, "backend": backend},
            )
        engine = str(context.get("engine") or "").strip().lower()
        if backend == "lightai":
            engine = engine or "kling"
            if engine not in _ENGINES:
                return ActionResult(success=False, error=f"未知 LightAI engine：{engine}。H3 请用 backend=minimax_h3。",
                                    data={"backend": backend})
        elif backend == "minimax_h3" and engine:
            return ActionResult(success=False, error="MiniMax H3 是独立后端，请去掉 LightAI 的 engine 参数",
                                data={"backend": backend})
        try:
            duration = int(context.get("duration", 15))
        except (ValueError, TypeError):
            return ActionResult(success=False, error="duration 需要整数秒")
        ratio = str(context.get("aspect_ratio") or "16:9")
        if backend != "minimax_h3" and ratio not in _ASPECT:
            return ActionResult(success=False, error=f"{backend} 画幅须为 {', '.join(_ASPECT)}")
        resolution = str(context.get("resolution") or "720p")
        if backend == "minimax_h3" and not 4 <= duration <= 15:
            return ActionResult(success=False, error="H3 时长须为 4–15 秒", data={"backend": backend})
        # H3 中档原生 768p。按实际规格执行 Drama 的 720p 成本锁。
        if backend == "minimax_h3":
            resolution = h3_video.native_resolution(resolution)
        try:
            duration, resolution, lock_err = apply_cost_lock(context, duration=duration, resolution=resolution)
        except VideoBriefError as exc:
            return ActionResult(success=False, error=str(exc), data={"invalid_brief": True})
        if lock_err:
            return ActionResult(success=False, error=lock_err, data={"cost_lock": True, "backend": backend})

        out_dir = self._out_dir(context)
        if out_dir is None:
            return ActionResult(
                success=False,
                error="无法定位 works/<slug>/video/，先调用 init_work_package",
            )
        dest = out_dir / filename
        engine_arg = f" engine={engine}" if backend == "lightai" else ""
        command = (
            f"gen_video backend={backend}{engine_arg} file={filename} "
            f"duration={duration} ratio={ratio} resolution={resolution}"
        )
        probe = probe_backend(backend)

        if backend == "minimax_h3":
            return await self._run_minimax_h3(
                context, dest=dest, out_dir=out_dir, filename=filename,
                prompt=prompt, duration=duration, ratio=ratio,
                resolution=resolution, backend=backend, command=command,
                probe=probe,
            )

        if backend in ("libtv", "dreamina"):
            return await self._run_cli_backend(
                context, dest=dest, out_dir=out_dir, filename=filename,
                prompt=prompt, duration=duration, ratio=ratio,
                resolution=resolution, backend=backend, command=command,
                probe=probe,
            )

        if backend != "lightai":
            return ActionResult(success=False, error=f"导演工单尚未适配后端 {backend}")
        return await self._run_lightai(
            context, dest=dest, out_dir=out_dir, filename=filename, prompt=prompt, duration=duration,
            ratio=ratio, resolution=resolution, engine=engine, command=command,
        )
