"""路线图生成、需求匹配和进度计算；数据库由调用方传入。"""
import json
import logging
import re
from datetime import timedelta

from repositories import milestones as records
from time_utils import elapsed_seconds, wall_now
from utils import generate_id, now_iso

logger = logging.getLogger("milestones")


async def generate_roadmap(project_id, project_name, description, *, store, replace=False):
    from llm_client import llm_client, set_llm_context, clear_llm_context
    try:
        if not replace and await records.has_milestones(store, project_id):
            return
        plan = None
        if llm_client.is_configured:
            set_llm_context(project_id=project_id, agent_type="RoadmapPlanner", action="generate_roadmap")
            try:
                plan = await _generate_with_llm(llm_client, project_name, description)
            except Exception as exc:
                logger.warning("模型生成里程碑失败，使用默认计划: %s", exc)
            finally:
                clear_llm_context()
        plan = plan or _generate_fallback(project_name, description)
        now, base = now_iso(), wall_now()
        rows = []
        for i, ms in enumerate(plan):
            start = base + timedelta(days=ms.get("start_offset_days", i * 14))
            rows.append({"id":generate_id("MS"), "project_id":project_id, "title":ms["title"],
                         "description":ms.get("description", ""), "sort_order":i, "planned_start":start.isoformat(),
                         "planned_end":(start + timedelta(days=ms.get("duration_days", 14))).isoformat(),
                         "created_at":now})
        await records.save_plan(store, project_id, rows, replace=replace)
    except Exception:
        logger.exception("生成项目 %s 路线图失败", project_id)


async def auto_associate_requirement(project_id, requirement_id, title, description, ticket_count=0, *, store):
    from llm_client import llm_client
    try:
        rows = await records.list_for_project(store, project_id)
        if not rows:
            return
        match = None
        if llm_client.is_configured:
            try:
                match = await _match_milestone_with_llm(llm_client, rows, title, description)
            except Exception as exc:
                logger.warning("里程碑匹配失败: %s", exc)
        if not match:
            match = next((r["id"] for r in rows if r["status"] in ("planned","in_progress")), None)
        if match and await records.associate(store, project_id, requirement_id, match):
            await update_milestone_progress(project_id, match, store=store)
    except Exception:
        logger.exception("需求 %s 关联里程碑失败", requirement_id)


def _progress(reqs, counts):
    if not counts:
        return int(reqs["done"] / reqs["n"] * 100)
    done = sum(counts.get(s,0) for s in ("deployed","testing_done"))
    partial = sum(counts.get(s,0) for s in ("development_done","acceptance_passed","testing_in_progress","deploying"))
    active = sum(counts.get(s,0) for s in ("architecture_in_progress","architecture_done",
                                           "development_in_progress","acceptance_rejected","testing_failed"))
    return min(100, int((done + 0.7 * partial + 0.3 * active) / sum(counts.values()) * 100))


async def update_milestone_progress(project_id, milestone_id, *, store):
    try:
        reqs, counts = await records.progress_counts(store, project_id, milestone_id)
        if not reqs["n"]:
            return
        ms = await records.get(store, project_id, milestone_id)
        if not ms:
            return
        progress, now = _progress(reqs, counts), now_iso()
        data = {"progress":progress, "updated_at":now}
        if progress >= 100:
            data.update(status="completed", actual_end=now)
        elif progress > 0:
            data["status"] = "in_progress"
            if ms.get("planned_end"):
                try:
                    if elapsed_seconds(ms["planned_end"]) > 0:
                        data["status"] = "delayed"
                except (ValueError,TypeError,OverflowError,OSError):
                    logger.debug("无效里程碑日期: %s", milestone_id)
            if not ms.get("actual_start"):
                data["actual_start"] = now
        await records.update(store, project_id, milestone_id, data)
    except Exception:
        logger.exception("更新里程碑 %s 进度失败", milestone_id)


async def refresh_all_milestones(project_id, *, store):
    for mid in await records.active_ids(store, project_id):
        await update_milestone_progress(project_id, mid, store=store)


async def _generate_with_llm(llm_client, project_name: str, description: str) -> list:
    """使用 LLM 生成里程碑列表"""
    prompt = f"""你是一位资深的项目规划专家。根据以下项目信息，生成合理的项目里程碑(Milestone)规划。

## 项目信息
- 名称：{project_name}
- 描述：{description or '暂无详细描述'}

## 要求
1. 生成 3~6 个里程碑，按时间顺序排列
2. 每个里程碑应该是一个有意义的交付节点
3. 包含合理的时间预估（天数）
4. 第一个里程碑应该是基础架构/MVP

## 输出格式
严格输出 JSON 数组，不要包含任何其他文字。每个元素：
```json
[
  {{
    "title": "里程碑标题（简洁，10字以内）",
    "description": "关键交付物和验收标准",
    "duration_days": 14,
    "start_offset_days": 0,
    "dependencies": []
  }}
]
```

start_offset_days 是从项目启动日算起的偏移天数。
dependencies 是依赖的里程碑索引数组（从0开始）。
duration_days 一般 7~30 天。
"""

    messages = [
        {"role": "system", "content": "你是项目规划专家。只输出 JSON 数组，不要任何额外说明。"},
        {"role": "user", "content": prompt},
    ]

    response = await llm_client.chat(messages, temperature=0.3, max_tokens=2000)

    # 解析 JSON
    json_match = re.search(r'\[.*\]', response, re.DOTALL)
    if not json_match:
        raise ValueError(f"LLM 返回无法解析为 JSON: {response[:200]}")

    milestones = json.loads(json_match.group())

    # 验证格式
    if not isinstance(milestones, list) or len(milestones) == 0:
        raise ValueError("LLM 返回的里程碑列表为空")

    for ms in milestones:
        if "title" not in ms:
            raise ValueError(f"里程碑缺少 title 字段: {ms}")
        ms.setdefault("description", "")
        ms.setdefault("duration_days", 14)
        ms.setdefault("start_offset_days", 0)

    return milestones[:6]  # 最多 6 个


def _generate_fallback(project_name: str, description: str) -> list:
    """规则引擎降级生成里程碑"""
    logger.info("[规则引擎] 为项目 %s 生成默认里程碑", project_name)

    return [
        {
            "title": "需求分析与架构设计",
            "description": "完成需求梳理、技术选型、系统架构设计",
            "duration_days": 7,
            "start_offset_days": 0,
        },
        {
            "title": "核心功能开发",
            "description": "实现核心业务功能和基础 API",
            "duration_days": 21,
            "start_offset_days": 7,
        },
        {
            "title": "功能完善与集成",
            "description": "完善辅助功能、前后端集成、UI 优化",
            "duration_days": 14,
            "start_offset_days": 28,
        },
        {
            "title": "测试与优化",
            "description": "全面测试、性能优化、Bug 修复",
            "duration_days": 10,
            "start_offset_days": 42,
        },
        {
            "title": "部署上线",
            "description": "部署环境搭建、数据迁移、上线发布",
            "duration_days": 5,
            "start_offset_days": 52,
        },
    ]


async def _match_milestone_with_llm(llm_client, milestones: list, req_title: str, req_desc: str) -> str:
    """LLM 智能匹配需求到最合适的里程碑"""
    ms_list = "\n".join(
        f"  [{i}] {ms['title']} — {ms.get('description', '')[:50]} (状态: {ms['status']})"
        for i, ms in enumerate(milestones)
    )

    prompt = f"""你是项目管理助手。请判断以下需求应该属于哪个里程碑。

## 里程碑列表
{ms_list}

## 新需求
- 标题：{req_title}
- 描述：{req_desc[:300]}

请只回复里程碑的索引编号（如 0、1、2），不要其他内容。
如果需求与所有里程碑都不太匹配，回复最接近的那个。
"""

    messages = [
        {"role": "system", "content": "只回复数字索引，不要任何其他文字。"},
        {"role": "user", "content": prompt},
    ]

    response = await llm_client.chat(messages, temperature=0.1, max_tokens=10)

    # 解析索引
    idx_match = re.search(r'\d+', response.strip())
    if idx_match:
        idx = int(idx_match.group())
        if 0 <= idx < len(milestones):
            return milestones[idx]["id"]

    return None
