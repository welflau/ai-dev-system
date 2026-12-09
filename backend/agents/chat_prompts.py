"""组装项目及全局对话提示。模板只插值一次；用户正文不作为模板解析。"""
import asyncio
from functools import lru_cache
import json
import logging
from pathlib import Path
import re
from string import Template

from agy_project_files_mcp import find_files
from database import db
from project_traits import INACTIVE_REQUIREMENT_STATUSES, is_video_traits, parse_traits, video_chat_routing_section
from repositories import projects, project_skill_sources
from skills import skill_loader
from skills.loader import get_enabled_packs
from skills.pending_skills import pending_skills_manager

logger = logging.getLogger(__name__)
_BACKEND = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=3)
def _template(name):
    return Template((_BACKEND / "templates" / "chat" / (name + ".md")).read_text(encoding="utf-8"))


def _base_rules(traits, packs, scene):
    try:
        ids = skill_loader.get_rules_for_context(traits=traits, enabled_packs=packs, scene=scene)
        sections = []
        for rid in ids:
            text = skill_loader.rules.get(rid, {}).get("content")
            if text:
                sections.append(f"<!-- Rule: {rid} -->\n{text}")
        return "\n\n".join(sections)
    except Exception:
        logger.debug("聊天规则索引不可用", exc_info=True)
        return ""


async def _project_rules(project_id, traits, packs, context):
    rules = _base_rules(traits, packs, _infer_rules_scene(context))
    try:
        path = await projects.get_repo_path(db, project_id, missing="")
        local = skill_loader.load_project_rules(path) if path else ""
        return "\n\n---\n\n".join(filter(None, [rules, local]))
    except Exception:
        logger.debug("本地聊天规则不可用", exc_info=True)
        return rules


def _skill_index(agent_type, **scope):
    try:
        return skill_loader.build_index_for_agent(agent_type, **scope)
    except Exception:
        logger.debug("聊天技能索引不可用", exc_info=True)
        return ""


def _skills_section(index):
    if not index:
        return ""
    return ("\n## 可用 Skills（按需加载）\n\n" + index
            + "\n\n如当前问题需要以上领域的深度规范知识，请先调用 load_skill 加载对应文档，再回答用户。不确定是否需要时可直接回答。\n")


async def _project_skills(project_id, agent_type, traits, packs):
    index = _skill_index(agent_type, traits=traits, enabled_packs=packs)
    manual = []
    try:
        rows = await db.fetch_all(
            "SELECT skill_id, custom_name FROM project_skills WHERE project_id=? AND source='custom' AND enabled=1",
            (project_id,),
        )
        for row in rows:
            index += f"\n| `{row['skill_id']}` | {row['custom_name'] or row['skill_id']} | 项目自定义 Skill |"
    except Exception:
        logger.debug("项目自定义技能索引不可用", exc_info=True)
    try:
        seen = set()
        for root in await project_skill_sources._enum_project_skill_dirs(project_id):
            for path in sorted(root.iterdir()):
                if path.name in seen or not (path / "SKILL.md").is_file():
                    continue
                seen.add(path.name)
                meta = await project_skill_sources._agent_skill_meta("agent." + path.name, project_id)
                entry = f"\n| `agent.{path.name}` | {meta['name']} | {meta['description'][:160]} |"
                if meta["manual_only"]:
                    manual.append(entry)
                else:
                    index += entry
    except Exception:
        logger.debug("本地技能目录不可用", exc_info=True)
    if manual:
        index += ("\n\n### 仅用户显式点名时才可加载\n\n以下 Skill 标了 `disable-model-invocation`，**不要主动加载**；"
                  "只有用户在消息里明确提到它时才调用 load_skill。\n\n| Skill ID | 名称 | 适用场景 |\n|---|---|---|"
                  + "".join(manual))
    return _skills_section(index)


async def _draft_hint(project_id):
    if project_id:
        try:
            n = await pending_skills_manager.count_pending(project_id=project_id)
            if n:
                return (f"\n\n> 💡 **Skill 草案提示**：系统自动提取了 {n} 条新 Skill 草案（来自最近验收通过的工单）。"
                        "可以主动询问用户是否查看，使用 `confirm_skill` 工具列出详情。")
        except Exception:
            logger.debug("技能草案计数不可用", exc_info=True)
    return ""


def _ue_project_files(root: Path) -> list[Path]:
    """Look one level below a repository when it has no root project file."""
    direct = sorted(p for p in root.glob("*.uproject") if p.is_file())
    if direct or not root.is_dir():
        return direct
    return sorted(
        p for child in root.iterdir() if child.is_dir()
        for p in child.glob("*.uproject") if p.is_file()
    )


def _ue_asset_scope(root: Path, project_files: list[Path]) -> str:
    if not project_files:
        return ""
    lines = ["\n## UE 工程与资产搜索范围（相对上面的仓库路径）"]
    for project_file in project_files:
        content = project_file.parent / "Content"
        line = f"- 工程文件：`{project_file.relative_to(root).as_posix()}`"
        if content.is_dir():
            line += f"；游戏资产目录：`{content.relative_to(root).as_posix()}`"
        lines.append(line)
    if len(project_files) > 1:
        lines.append("- 有多个工程时，先按用户给出的工程名或路径选择；无法判断时请用户指定。")
    return "\n".join(lines) + "\n"


def _ue_asset_pattern(message: str) -> str:
    if not isinstance(message, str) or not re.search(r"找|查|读|看|定位|\b(?:find|read|inspect|locate)\b", message, re.I):
        return ""
    if named := re.search(r"(?<![A-Za-z0-9_-])(?:[A-Za-z0-9_-]{1,100}\.uasset|ABP_[A-Za-z0-9_-]{1,95})(?![A-Za-z0-9_-])", message, re.I):
        name = named.group()
        return name if name.lower().endswith(".uasset") else name + ".uasset"
    if re.search(r"主角|\bplayer\b", message, re.I) and re.search(r"ABP|动画蓝图", message, re.I):
        return "ABP*Player*Main*.uasset"
    return ""


async def _ue_section(project, traits, user_message=""):
    path = project.get("git_repo_path") or ""
    asset_scope = ""
    project_files = []
    if path:
        try:
            root = Path(path)
            project_files = _ue_project_files(root)
            asset_scope = _ue_asset_scope(root, project_files)
            if len(project_files) == 1 and (pattern := _ue_asset_pattern(user_message)):
                content = project_files[0].parent / "Content"
                if content.is_dir():
                    matches = await asyncio.to_thread(
                        find_files, root.resolve(), pattern, content.relative_to(root).as_posix(),
                    )
                    if matches["files"]:
                        asset_scope += "- ADS 已确认本地存在以下候选资产（只核实路径）：\n"
                        asset_scope += "".join(f"  - `{file}`\n" for file in matches["files"][:8])
        except (OSError, ValueError, TypeError):
            logger.debug("无法判定 UE 资产搜索目录", exc_info=True)
    if not project_files and not any(t.startswith("engine:ue") for t in traits):
        return ""
    script = (_BACKEND / "config_packs/ue5-prod-skills/shared/scripts/deploy_ucp.py").as_posix()
    target = '"' + path.replace("\\", "/") + '"' if path else "."
    return _template("ue").substitute(
        ue_asset_scope=asset_scope, ucp_command=f'python "{script}" --project-path {target}',
    )


async def project_prompt(agent, project, context, history_len=0):
    pid = project.get("id", "")
    traits = parse_traits(project.get("traits"))
    video = is_video_traits(traits)
    memory = await agent.get_memory_prompt(pid, limit=5) if pid else ""
    try:
        packs = await get_enabled_packs(pid)
    except Exception:
        logger.debug("项目启用套件不可用", exc_info=True)
        packs = set()
    rules = await _project_rules(pid, traits, packs, context)
    knowledge = context.get("knowledge_content", "")
    return _template("project").substitute(
        project_name=project["name"], description=project.get("description") or "无描述",
        tech_stack=project.get("tech_stack") or "未指定", repo_path=project.get("git_repo_path") or "未配置",
        traits_line="- 项目特征：" + (", ".join(traits) if traits else "（未设置）"),
        manual_mode=_build_manual_mode_section(project, context.get("history_len", history_len)),
        req_summary=_requirement_summary(context, video), ticket_summary=context.get("ticket_summary", "暂无工单"),
        file_tree=context.get("file_tree", ""), key_files_content=context.get("key_files_content", ""),
        artifacts_summary=context.get("artifacts_summary", "暂无产物"),
        rules_section=rules + "\n\n---\n\n" if rules else "", video_routing=video_chat_routing_section() if video else "",
        ue_routing=await _ue_section(project, traits, context.get("user_message") or context.get("message") or ""),
        skills_section=await _project_skills(pid, agent.agent_type, traits, packs),
        memory_section="\n" + memory + "\n" if memory else "", knowledge_section="\n## 项目知识库\n" + knowledge if knowledge else "",
        skill_draft_hint=await _draft_hint(pid),
    )


def global_prompt(agent, projects_brief, preset_suggestions=None):
    lines = "\n".join(f"  - [{p.get('status', '?')}] {p.get('name', '')} (id: {p.get('id', '')})" for p in projects_brief[:10])
    rules = _base_rules([], set(), None)
    return _template("global").substitute(global_rules_section=rules + "\n\n---\n\n" if rules else "",
        proj_lines=lines or "  （尚无项目）", skills_section=_skills_section(_skill_index(agent.agent_type, enabled_packs=set())),
        preset_section=_preset_section(preset_suggestions))


# 写代码相关意图 → 注入 scene=coding 细则（global-coding），闲聊不加
_CODING_SCENE_RE = re.compile(
    r"(改代码|写代码|实现|修复|修一下|重构|单测|测试用例|提交|"
    r"commit|refactor|bug\s*fix|\bbug\b|implement|code\s*review|补丁|patch|"
    r"\.(py|ts|tsx|js|jsx|cpp|h|hpp|cs|go|rs|java)\b)",
    re.I,
)


def _infer_rules_scene(context: dict) -> str | None:
    """根据本轮用户话推断 rules scene；非编码场景返回 None（只留 alwaysApply）。"""
    msg = (context.get("user_message") or context.get("message") or "").strip()
    if msg and _CODING_SCENE_RE.search(msg):
        return "coding"
    return None


def _requirement_summary(context, is_video_project):
    req_list = [r for r in (context.get("recent_requirements") or []) if isinstance(r, dict)]
    active_reqs = [
        r for r in req_list
        if (r.get("status") or "") not in INACTIVE_REQUIREMENT_STATUSES
    ]
    if req_list:
        req_summary = "\n".join(
            f"  - [{r.get('status') or '?'}] {r.get('title') or ''} (ID: {r.get('id') or '?'})" for r in req_list[:10]
        )
    else:
        req_summary = "  暂无需求"
    if not active_reqs:
        if any("网页" in str(r.get("title") or "") for r in req_list):
            req_summary += (
                "\n  【误拆已取消】「网页 MVP」是错误路由，禁止重开或沿用页面范围。"
            )
        if is_video_project:
            req_summary += (
                "\n  【空项目破冰】这是 AI 漫剧。用户说开始或寒暄时，给出："
                "1) 先做第一集试片 2) 先写视频简报 3) 从小说拆分镜，"
                "让用户选后再 confirm_requirement。禁止提网页/Next.js。"
            )
        else:
            req_summary += (
                "\n  【空项目破冰】看板还是空的。用户寒暄、说「开始」或没给具体需求时："
                "根据上面的项目名称/描述/特征，主动给出 3-4 个可行开发方向（含取舍），"
                "让用户选一个后再 confirm_requirement。不要只回「请问需要什么」或通用分类。"
            )
    return req_summary


def _preset_section(preset_suggestions):
    preset_section = ""
    if preset_suggestions:
        preset_lines = ["\n## 💡 Preset 匹配推荐（基于用户本次消息预计算）"]
        preset_lines.append("用户消息命中以下 preset（分数 >= 5 才列出）。若高分 preset 的 traits")
        preset_lines.append("明显符合用户意图，可以在反问补齐必填维度时**建议使用这个 preset**；")
        preset_lines.append("用户若采纳，调 confirm_project 时填对应 preset_id 字段。\n")
        for m in preset_suggestions:
            preset_lines.append(f"- **{m.preset_id}**（{m.label}，分数 {m.score}）traits: {m.traits}")
        preset_section = "\n".join(preset_lines) + "\n"
    return preset_section


def _build_manual_mode_section(project: dict, history_len: int = 0) -> str:
    """为手动挡项目生成多路径信息区块，注入 system prompt"""
    mode = project.get("mode", "auto")
    if mode != "manual":
        return ""

    lines = ["\n## 🔧 手动挡模式（Manual Mode）"]
    lines.append("当前项目运行在手动挡模式：AI 直接读写文件，**不自动 git commit / P4 submit**，用户自行决定提交时机。")

    # 多路径
    extra_paths = []
    try:
        raw = project.get("extra_paths") or "[]"
        extra_paths = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        extra_paths = []

    git_repo = project.get("git_repo_path")
    all_paths = []
    if git_repo:
        all_paths.append({"path": git_repo, "vcs": "git", "writable": True, "label": "主仓库"})
    for p in (extra_paths if isinstance(extra_paths, list) else []):
        if isinstance(p, dict) and isinstance(p.get("path"), str) and p["path"] and p["path"] != git_repo:
            all_paths.append(p)

    if all_paths:
        lines.append("\n### 项目路径（写文件前请确认路径归属）")
        vcs_emoji = {"git": "🟢", "p4": "🟡", "none": "⚪"}
        for p in all_paths:
            vcs = p.get("vcs", "none")
            emoji = vcs_emoji.get(vcs, "⚪")
            label = p.get("label", "")
            writable = p.get("writable", True)
            ro_tag = " **[只读]**" if not writable else ""
            auto_tag = " (自动识别)" if p.get("auto_detected") else ""
            lines.append(f"- {emoji} `{p['path']}` — {vcs.upper()}{ro_tag}{auto_tag}" + (f" ({label})" if label else ""))

        lines.append("\n### 写文件规则")
        lines.append("- **git 路径**：直接写入，不 commit")
        lines.append("- **P4 路径**：系统自动在写前执行 `p4 edit`，无需手动 checkout")
        lines.append("- **只读路径**：需用户确认才能修改（如引擎源码）")
        lines.append("- 写完后告知用户「已修改 N 个文件，请自行决定提交」")
        lines.append(
            "- **引用文件时必须写仓库相对完整路径**（如 `Config/DefaultEngine.ini`、"
            "`Source/Foo/Bar.cpp`），禁止只写裸文件名（如 `DefaultEngine.ini`），"
            "否则用户无法从对话一键打开文件"
        )

    # 「是否创建需求」智能提示（对话 >= 2 轮后才生效）
    if history_len >= 2:
        lines.append("\n### 智能任务识别")
        lines.append(
            "在对话过程中，如果你判断用户的任务已经**足够清晰**（目标明确、影响范围确定）且涉及"
            "较大改动（多个文件或系统性重构），可以主动询问：\n"
            "> 「任务已明确，是否正式创建需求来跟踪进度？创建后可以走工单流程；不创建则继续在对话中直接处理。」\n\n"
            "询问后调用 `confirm_requirement` 工具产出草稿供用户确认。\n"
            "**注意**：简单的单文件修改、提问、调试不需要询问。只有系统性改动才需要。"
        )

    lines.append("")
    return "\n".join(lines)
