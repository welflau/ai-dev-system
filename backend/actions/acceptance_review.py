"""
Action: 产品验收（基于运行效果截图，真实 vision LLM 看图判断）
流程：启动 HTTP server → Playwright 截图 → 截图 base64 作为 vision content 发给 LLM → 判断
"""
from llm.public_config import model_config
import asyncio
import base64
from dataclasses import dataclass
import shutil
import sys
import subprocess
import time
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional
from actions.base import ActionBase, ActionResult
from actions.action_node import ActionNode
from actions.schemas import ReviewOutput
from git_manager import git_manager

logger = logging.getLogger("action.acceptance_review")


def _load_screenshot_as_data_url(screenshot_path: str, project_id: str) -> Optional[str]:
    """读取截图文件 → base64 data URL
    screenshot_path 可能是仓库相对路径（screenshots/xxx.png）或绝对路径。
    返回 `data:image/png;base64,xxxx` 格式，供 ActionNode vision 用。失败返回 None。
    """
    if not screenshot_path:
        return None
    try:
        path = Path(screenshot_path)
        # 非绝对路径 → 相对仓库根目录
        if not path.is_absolute():
            repo_dir = git_manager._repo_path(project_id)
            path = repo_dir / screenshot_path
        if not path.exists():
            logger.warning("验收截图不存在: %s", path)
            return None
        ext = path.suffix.lower().lstrip(".")
        media_type = {"png": "image/png", "jpg": "image/jpeg",
                      "jpeg": "image/jpeg", "webp": "image/webp"}.get(ext, "image/png")
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        return f"data:{media_type};base64,{b64}"
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("加载验收截图失败: %s — %s", screenshot_path, e)
        return None


@dataclass(frozen=True)
class _ReviewInput:
    title: str
    pass_score: int
    screenshot_path: str
    checklist: str
    docs_prefix: str


class AcceptanceReviewAction(ActionBase):

    @property
    def name(self) -> str:
        return "acceptance_review"

    @property
    def description(self) -> str:
        return "产品验收：运行页面截图，对比需求判断效果是否符合"

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        ticket_title = context.get("ticket_title", "")
        ticket_description = context.get("ticket_description", "")
        dev_result = context.get("dev_result", {})
        docs_prefix = context.get("docs_prefix", "docs/")
        project_id = context.get("project_id", "")
        existing_files = context.get("existing_files", [])
        module = context.get("module", "other")

        # SOP 配置
        sop = context.get("sop_config", {})
        pass_score = sop.get("pass_score", 6)
        check_items = sop.get("check_items", [
            "页面能否正常打开",
            "功能是否符合需求描述",
            "界面是否美观合理",
        ])

        # 产出文件列表
        dev_files = []
        if isinstance(dev_result, dict):
            fd = dev_result.get("files", {})
            if isinstance(fd, dict):
                dev_files = list(fd.keys())
        repo_code_files = [f for f in existing_files if not f.startswith(("docs/", "tests/", ".git", "build/"))]

        is_cli_mode, screenshot_path, screenshot_info, screenshot_data_url = await self._review_screenshot(
            module, project_id, docs_prefix)

        check_items, plugin_evidence_md, plugin_rules_md = await self._plugin_evidence(
            context, check_items, dev_files, is_cli_mode)

        # 构建验收上下文（基于效果 + 插件客观运行证据）
        checklist = "\n".join(f"  {i+1}. {item}" for i, item in enumerate(check_items))

        vision_hint = ""
        if screenshot_data_url:
            vision_hint = (
                "\n\n## 🔍 验收重点（有截图）\n"
                "你会看到一张页面运行截图。请**直接观察截图**判断：\n"
                "  - 需求描述里的功能在截图里能否看到？（UI 元素/文字/位置/样式）\n"
                "  - 不要基于文件名/代码列表猜测——以**截图为唯一事实**\n"
                "  - 截图里能看到的功能 = 实现；看不到 = 未实现。"
            )

        req_context = f"""## 验收任务: {ticket_title}

## ⚠️ 验收边界（务必先读）
- 本次验收对象是**本工单的交付物**：{ticket_title}
- 仓库里的类型定义 / 接口预留 / 配置字段，多是为**后续工单**准备的脚手架——「字段存在」≠「对应功能已实现」
- 严禁把整个需求的验收要点（PRD 里其他模块的功能）套到本工单上
- 只判断一件事：本工单描述里承诺的东西，是否真正交付并可用

## ⚠️ 事实来源（唯一依据，务必先读）
- 下方的【产出文件】【仓库已有文件】【自动化试玩客观报告】【核心代码实现摘要】，
  是系统**从项目真实仓库读取后注入**的既成事实，等同于「文件确实存在」。
- **严禁列出 / 扫描 / 统计当前工作目录的文件树**，也**严禁以「工作目录里 0 个文件 /
  找不到某文件」判定交付物缺失**——CLI 评审进程的工作目录与项目仓库是两回事，
  工作目录里看不到仓库文件是正常现象，不是交付物缺失的证据。
- 判断依据只有：上面注入的产出清单 + 客观运行报告 + 源码摘要 + 工单描述。
  不要自行去文件系统核实，不要因为「没读到文件」就判不通过。

## 需求描述（即本工单描述）
{ticket_description[:500]}

## 产出文件
{', '.join(dev_files[:10]) or '无'}
仓库已有文件: {', '.join(repo_code_files[:10]) or '无'}

## 开发备注
{str(dev_result.get('notes', ''))[:200]}
{screenshot_info}{vision_hint}{plugin_evidence_md}

## 验收检查清单
{checklist}

## 验收标准
- 有 vision 截图输入时，结合截图判断；若当前为纯文本模式（无 vision 图片流），**严禁因为无法用工具读取本地截图文件而判 0 分**，必须依据上方提供的【自动化试玩客观报告】与【核心代码实现摘要】判断功能是否已实现
- 注入的产出清单 / 源码摘要 / 运行报告是唯一事实来源；严禁用工作目录文件树或「文件数=0」推翻它们
- 功能符合**本工单描述** = 通过（不是符合整个需求）
- 评分 {pass_score} 分及以上为通过{plugin_rules_md}"""

        node_instruction = (
            "作为产品经理，综合自动化运行检测报告与核心代码实现判断需求是否达标。"
            "【产出文件/仓库已有文件/源码摘要/客观运行报告】是系统从真实仓库读取后注入的既成事实，"
            "严禁列出或统计当前工作目录的文件树，严禁以「工作目录 0 个文件/找不到文件」判定交付物缺失——"
            "评审进程的工作目录与项目仓库无关，看不到文件是正常的。"
            "也不得因纯文本环境下无法直接读取截图文件而判 0 分。"
            "反馈第一句必须先明确「本工单交付物是否完成」，再展开细节；不要用整个需求的功能清单来评判本工单。"
            if is_cli_mode
            else "作为产品经理，基于**截图里看得见的运行效果**验收。只判断截图里能不能看到需求里提到的功能，不要猜测代码。"
        )
        node = ActionNode(
            key="acceptance_review",
            expected_type=ReviewOutput,
            instruction=node_instruction,
        )
        await node.fill(
            req=req_context,
            llm=self.model_client,
            max_tokens=1500,
            images=[screenshot_data_url] if screenshot_data_url else None,
        )
        if screenshot_data_url:
            logger.info("🖼️ 验收使用 vision 模式（截图已作为 vision content 传给 LLM）")

        report = _ReviewInput(ticket_title, pass_score, screenshot_path, checklist, docs_prefix)
        return self._review_result(context, node, report)

    async def _review_screenshot(self, module, project_id, docs_prefix):
        # === 核心：运行页面并截图 ===
        screenshot_info = ""
        screenshot_path = ""
        screenshot_data_url: Optional[str] = None
        eff_client = await self.query_model()
        is_cli_mode = model_config(eff_client).api_format == "cli"

        if module in ("frontend", "design", "other") and project_id:
            screenshot_result = await self._run_and_screenshot(project_id, docs_prefix)
            if screenshot_result:
                screenshot_path = screenshot_result.get("url", "")
                if is_cli_mode:
                    screenshot_info = (
                        f"\n\n## 页面运行状态\n"
                        f"Playwright 无头浏览器已成功打开页面并完成渲染（截图已归档至 `{screenshot_path}`；"
                        f"当前评审为纯文本环境，无需也不要尝试用工具去读取该图片文件，请直接结合下方的自动化试玩客观报告与核心代码实现进行验收）。"
                    )
                else:
                    screenshot_data_url = _load_screenshot_as_data_url(screenshot_path, project_id)
                    if screenshot_data_url:
                        screenshot_info = "\n\n## 页面运行截图\n**已附带截图作为 vision 输入，请直接观察截图内容判断功能是否实现，不要猜测。**"
                    else:
                        # 截图拍了但读不出来（路径错等）→ 降级到文本描述
                        screenshot_info = f"\n\n## 页面运行截图\n截图保存在: {screenshot_path}（但 vision 加载失败，本次仅能按代码/文件名判断）"
        return is_cli_mode, screenshot_path, screenshot_info, screenshot_data_url

    @staticmethod
    async def _plugin_evidence(context, check_items, dev_files, is_cli_mode):
        # === 插件派生验收能力（如 plugins/h5/acceptance.py）===
        # actions/__init__ 在插件注册表导入 ActionBase 时装配此类；实际执行时才取插件实现。
        from plugins.acceptance import build_plugin_acceptance_evidence
        plugin_acc = await build_plugin_acceptance_evidence(context)
        plugin_evidence_md = ""
        plugin_rules_md = ""
        if plugin_acc:
            extra_items = plugin_acc.get("extra_check_items") or []
            for item in extra_items:
                if item not in check_items:
                    check_items = list(check_items) + [item]
            if plugin_acc.get("evidence_markdown"):
                plugin_evidence_md = "\n\n" + str(plugin_acc["evidence_markdown"]).strip()
            if plugin_acc.get("acceptance_rules"):
                plugin_rules_md = "\n" + str(plugin_acc["acceptance_rules"]).strip()
        elif is_cli_mode:
            # 通用兜底：CLI 纯文本模式下若无插件提供代码摘要，也附带关键代码片段避免模型因看不到文件拒审
            existing_code = context.get("existing_code") or {}
            if existing_code:
                snippets = []
                for fp in (dev_files or list(existing_code.keys()))[:5]:
                    if fp in existing_code and not fp.startswith("docs/"):
                        snippets.append(f"### `{fp}`\n```\n{str(existing_code[fp])[:1200]}\n```")
                if snippets:
                    plugin_evidence_md = "\n\n## 📄 核心代码实现摘要\n" + "\n\n".join(snippets)
        return check_items, plugin_evidence_md, plugin_rules_md

    def _review_result(self, context, node, report):
        ticket_title, pass_score = report.title, report.pass_score
        screenshot_path, checklist = report.screenshot_path, report.checklist
        docs_prefix = report.docs_prefix
        review = node.instruct_content
        # 降级 ≠ 通过。LLM 超时/异常时 instruct_content 是 ReviewOutput 的默认值
        # （passed=True, score=6），而 pass_score 默认也是 6 —— 不拦就等于
        # 「验收超时自动通过」。TK-20260920-ce79a9 正是这么放行了一个只有
        # console.log 空壳的工单。降级一律判不通过，让 SOP 走 reject_goto 返工。
        degrade_issues = []
        if node.degraded:
            logger.error("🚫 验收降级判不通过: %s | %s", ticket_title[:20], node.degrade_reason)
            score = 0
            passed = False
            status = "acceptance_rejected"
            degrade_note = node.degrade_reason
            # 降级时 review 是 schema 默认模型（issues=[]），不填真实原因的话
            # orchestrator 的 reject 日志只会打印「原因: []」（照抄 code_review.py:131）。
            degrade_issues = [f"验收未执行（LLM 降级）: {degrade_note}"]
        else:
            score = review.score if review else 7
            passed = score >= pass_score
            status = "acceptance_passed" if passed else "acceptance_rejected"
            degrade_note = ""

        # 生成验收报告
        screenshot_md = ""
        if screenshot_path:
            screenshot_md = f"\n## 运行效果截图\n\n![验收截图](screenshots/{screenshot_path.split('/')[-1]})\n"

        review_md = f"""# 产品验收 — {ticket_title}

## 结果: {'✅ 通过' if passed else '❌ 不通过'}
{f'''
> 🚫 **本次验收未真正执行**：{degrade_note}
> LLM 未返回有效结论，按「降级不放行」处理（降级读默认值会把超时当成通过）。
''' if degrade_note else ''}
| 项目 | 值 |
|------|------|
| 评分 | {score}/10 (通过线: {pass_score}) |
| 状态 | {status} |

## 反馈
{degrade_note or (review.feedback if review else '-')}

## 检查清单
{checklist}
{screenshot_md}
## 问题
{chr(10).join(f'- {i}' for i in (review.issues if review else [])) or ('验收未执行（LLM 降级）' if degrade_note else '无')}
"""

        log_fn = logger.error if degrade_note else logger.info
        log_fn("📋 验收: %s → %s (score=%d)", ticket_title[:20], status, score)

        # 验收通过后异步触发 Skill 提取（不阻塞主流程）
        if passed:
            # agent_type 从 context 取：Action 基类没有这个属性（那是 Agent 的），
            # 原先写 self.agent_type 会抛 AttributeError —— 而且它在 `if passed`
            # 里，等于「验收一通过就崩」，工单永远拿不到 acceptance_passed。
            # TK-20260817-39e0d4 就是这么卡住的：321 轮全崩在这一行。
            asyncio.create_task(
                _async_extract_skill(
                    ticket_id=context.get("ticket_id", ""),
                    project_id=context.get("project_id", ""),
                    agent_type=context.get("agent_type") or "ProductAgent",
                    project_traits=context.get("project_traits", []),
                    llm_client=self._model_override,
                )
            )

        review_data = review.model_dump() if review else {}
        if degrade_note:
            review_data["issues"] = degrade_issues
        return ActionResult(
            success=True,
            data={
                "status": status,
                "review": review_data,
                "issues": degrade_issues,
                "degraded": bool(degrade_note),
                "degrade_reason": degrade_note,
                "screenshot_path": screenshot_path,
                "screenshots": [screenshot_path] if screenshot_path else [],
            },
            message=f"验收未执行（LLM 降级）: {degrade_note}" if degrade_note else "",
            files={f"{docs_prefix}acceptance-review.md": review_md},
        )

    async def _run_and_screenshot(self, project_id: str, docs_prefix: str) -> Dict:
        """启动 HTTP server → 截图 → 返回截图信息"""

        repo_dir = git_manager._repo_path(project_id)
        # Vite / 现代打包项目若已产出 dist/index.html，优先服务 dist/（否则根 index.html 引用 /src/main.ts 无法被静态 http.server 执行）
        serve_dir = repo_dir / "dist" if (repo_dir / "dist" / "index.html").is_file() else repo_dir
        index_path = serve_dir / "index.html"
        if not index_path.exists():
            return {}

        screenshots_dir = repo_dir / docs_prefix.rstrip("/") / "screenshots"
        screenshots_dir.mkdir(parents=True, exist_ok=True)

        port = 19600 + (abs(hash(project_id)) % 400)
        proc = None

        try:
            proc = subprocess.Popen(
                [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                cwd=str(serve_dir), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            await asyncio.sleep(2)
            if proc.poll() is not None:
                return {}

            fname = f"acceptance_{int(time.time())}.png"
            fpath = screenshots_dir / fname
            ok = await self._capture(port, str(fpath))

            if ok:
                rel_path = f"{docs_prefix}screenshots/{fname}"
                logger.info("📸 验收截图: %s", rel_path)
                return {"filename": fname, "url": rel_path, "path": str(fpath)}

        except Exception as e:
            logger.warning("验收截图失败: %s", e)
        finally:
            if proc:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()

        return {}

    async def _capture(self, port: int, output_path: str) -> bool:
        """Playwright → Chrome headless → 跳过"""
        url = f"http://localhost:{port}/"

        try:
            from playwright.async_api import async_playwright
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                page = await browser.new_page(viewport={"width": 1280, "height": 800})
                await page.goto(url, wait_until="networkidle", timeout=15000)
                await asyncio.sleep(1)
                await page.screenshot(path=output_path, full_page=True)
                await browser.close()
                return True
        except Exception as exc:
            logger.debug("Playwright 截图不可用，尝试本地无头 Chrome: %s", exc)

        try:
            chrome = shutil.which("chrome") or shutil.which("google-chrome")
            if not chrome:
                for p in ["C:/Program Files/Google/Chrome/Application/chrome.exe",
                           "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe"]:
                    if Path(p).exists():
                        chrome = p
                        break
            if chrome:
                subprocess.run([chrome, "--headless", "--disable-gpu", "--no-sandbox",
                                f"--screenshot={output_path}", "--window-size=1280,800", url],
                               capture_output=True, timeout=15)
                if Path(output_path).exists() and Path(output_path).stat().st_size > 0:
                    return True
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("无头 Chrome 截图失败: %s", exc)

        return False


async def _async_extract_skill(
    ticket_id: str, project_id: str, agent_type: str, project_traits: list, *, llm_client=None
) -> None:
    """验收通过后异步提取 Skill（fire-and-forget，失败静默）"""
    try:
        from actions.skill_extractor import SkillExtractorAction
        action = SkillExtractorAction(llm_client=llm_client)
        await action.run({
            "ticket_id": ticket_id,
            "project_id": project_id,
            "agent_type": agent_type,
            "project_traits": project_traits,
        })
    except Exception as e:
        logging.getLogger("skill_extractor").debug("异步 Skill 提取失败（忽略）: %s", e)
