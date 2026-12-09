"""由 SOP 配置计算展示顺序和阶段状态；无需读取 YAML 或启动编排器。"""
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger("sop")


def _get_next_status(stage: Dict) -> Optional[str]:
    """推断阶段执行后的中间状态（in_progress）"""
    agent = stage.get("agent", "")
    action = stage.get("action", "")

    # 常见的 in_progress 状态映射
    status_map = {
        ("PlannerAgent", "write_prd"): "planning_in_progress",
        ("ArchitectAgent", "design_architecture"): "architecture_in_progress",
        ("DevAgent", "develop"): "development_in_progress",
        ("DevAgent", "rework"): "development_in_progress",
        ("DevAgent", "fix_issues"): "development_in_progress",
        ("TestAgent", "run_tests"): "testing_in_progress",
    }

    mapped = status_map.get((agent, action))
    if mapped:
        return mapped
    # 未进表的 stage（如视频 SOP 的 director_*）也要有 in_progress，
    # 否则工单一直停在 trigger_on（pending），30s 轮询会当成新单反复派发。
    sid = (stage.get("id") or "").strip()
    if sid:
        return f"{sid}_in_progress"
    return None


# 终态状态（SOP 之外，硬性附加到线性序尾部）
_TERMINAL_STATUSES = ["deploying", "deployed"]


def _statuses_for_sop_stage(stage: Dict) -> List[str]:
    """某 SOP 阶段"处于该阶段中"的工单 status 集（按进入顺序）：
    [_in_progress（如有）, success_status, reject_status（如有）]"""
    result: List[str] = []
    in_progress = _get_next_status(stage)
    if in_progress:
        result.append(in_progress)
    success = stage.get("success_status")
    if success:
        result.append(success)
    reject = stage.get("reject_status")
    if reject:
        result.append(reject)
    return result


def _build_status_linear_order(sop_stages: List[Dict]) -> List[str]:
    """按 SOP 声明顺序走一遍，收集所有可能的工单 status 并排线性序"""
    order = ["pending"]
    seen = set(order)
    for stage in sop_stages:
        for s in _statuses_for_sop_stage(stage):
            if s not in seen:
                order.append(s)
                seen.add(s)
    for s in _TERMINAL_STATUSES:
        if s not in seen:
            order.append(s)
            seen.add(s)
    return order


def _classify_stages(sop_ids, sop_by_id, linear_idx):
    # 找该 UI 组的"主 SOP stage"（第一个非返工 stage）——
    # 返工 stage 特征：success_status 映射回 earlier UI group（reject_goto 机制带回前置 UI 组）
    primary_sid = None
    rework_sids: List[str] = []
    for sid in sop_ids:
        sstage = sop_by_id.get(sid)
        if not sstage:
            continue
        success = sstage.get("success_status")
        # 若 success_status 属于"更早 UI 组"内工单会进入的 status（即本 stage 是返工型）
        # 粗判：success_status 在 linear_order 中早于该 UI 组其他 stage 的 _in_progress
        if primary_sid is None:
            primary_sid = sid
        elif success and success in linear_idx:
            first_in_main = _get_next_status(sop_by_id[primary_sid]) \
                or sop_by_id[primary_sid].get("success_status")
            if first_in_main and first_in_main in linear_idx \
                    and linear_idx[success] < linear_idx[first_in_main]:
                rework_sids.append(sid)
            # 否则视作续写主流程的 stage（如 acceptance 接 development）
    return primary_sid, rework_sids


def build_pipeline_stages(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    从 SOP 配置派生 Pipeline UI 的阶段定义。

    入参：SOP config（由 load_sop 加载）
    返回：
      {
        "order": ["stage_key", ...],                 # UI stage key 顺序
        "defs": [                                    # 每个 UI stage 的定义
          {"key", "name", "icon", "synthetic" / "sop_stages", "in_statuses": [...]},
          ...
        ],
        "past": {"stage_key": {status, ...}, ...},   # 判定 stage 已完成的 status 集
        "pre":  {"stage_key": {status, ...}, ...},   # 判定 stage 未开始的 status 集
      }

    注意：
    - synthetic 合成阶段（需求分析 / 合入Develop）不进 past/pre（上层用需求级 status 判定）
    - past_i = 从"第一个 SOP 子阶段的 success_status"往后的所有线性序 status
    - pre_i  = 第一个"处理中"status（_in_progress 或无则 success）之前的所有 status
    """
    sop_stages = config.get("stages", [])
    view_cfg = config.get("pipeline_view", {}) or {}
    ui_stages = view_cfg.get("stages", []) or []

    if not ui_stages:
        # 没配 pipeline_view：回退到硬编码兼容模式（避免破坏）
        return _legacy_pipeline_stages()

    # SOP id → stage 对象索引
    sop_by_id = {s.get("id"): s for s in sop_stages if s.get("id")}

    linear = _build_status_linear_order(sop_stages)
    linear_idx = {s: i for i, s in enumerate(linear)}

    # sop_stage id → 它所属的 UI group key（反向索引，用于 reject_goto 判定）
    sop_to_ui: Dict[str, str] = {}
    for ui in ui_stages:
        for sid in ui.get("sop_stages") or []:
            sop_to_ui[sid] = ui["key"]

    # UI group key → 声明序索引（用于判定"前置/后置 UI 组"）
    ui_order_idx = {ui["key"]: i for i, ui in enumerate(ui_stages)}

    defs: List[Dict[str, Any]] = []
    past: Dict[str, set] = {}
    pre: Dict[str, set] = {}
    order_keys: List[str] = []

    for ui in ui_stages:
        key = ui.get("key")
        if not key:
            continue
        order_keys.append(key)

        entry = {
            "key": key,
            "name": ui.get("name", key),
            "icon": ui.get("icon", ""),
            "description": ui.get("description", ""),
        }

        if ui.get("synthetic"):
            entry["synthetic"] = ui["synthetic"]
            entry["in_statuses"] = []
            defs.append(entry)
            continue

        sop_ids = ui.get("sop_stages") or []
        entry["sop_stages"] = sop_ids

        primary_sid, rework_sids = _classify_stages(sop_ids, sop_by_id, linear_idx)

        # 收集 in_statuses —— 仅聚合主 SOP stage + 续写 stage 的 status，
        # 排除返工 stage（其 success 指向更早 UI 组）
        in_set: List[str] = []
        for sid in sop_ids:
            if sid in rework_sids:
                continue
            sstage = sop_by_id.get(sid)
            if not sstage:
                logger.warning("pipeline_view 引用了不存在的 SOP stage: %s", sid)
                continue
            for s in _statuses_for_sop_stage(sstage):
                if s not in in_set:
                    in_set.append(s)
        entry["in_statuses"] = in_set
        # running_statuses：yaml 里显式给的"正在运行该 UI 组"的状态集；
        # 不给的话回退为 in_statuses 第一个（通常是 _in_progress）
        running = ui.get("running_statuses")
        if running is not None:
            entry["running_statuses"] = list(running)
        elif in_set:
            entry["running_statuses"] = [in_set[0]]
        else:
            entry["running_statuses"] = []

        # past / pre 基于主 SOP stage
        if primary_sid:
            primary_stage = sop_by_id[primary_sid]
            first_success = primary_stage.get("success_status")
            if first_success and first_success in linear_idx:
                start = linear_idx[first_success]
                past_set = set(linear[start:])
                # 排除"reject 后会回退到更早状态"的 reject_status
                # （例：testing 组的 testing_failed → fix_issues → success 指向 development_done
                # 比 testing 组的 first_success 早，说明是真正的回退，不算"过了测试"）
                for sid in sop_ids:
                    sstage = sop_by_id.get(sid)
                    if not sstage:
                        continue
                    reject = sstage.get("reject_status")
                    reject_goto = sstage.get("reject_goto")
                    if not reject or not reject_goto:
                        continue
                    goto_stage = sop_by_id.get(reject_goto)
                    if not goto_stage:
                        continue
                    goto_success = goto_stage.get("success_status")
                    if not goto_success or goto_success not in linear_idx:
                        continue
                    # 若 reject_goto 的最终落点早于本 UI 组的 first_success 起点，说明回退
                    if linear_idx[goto_success] < start:
                        past_set.discard(reject)
                past[key] = past_set
            else:
                past[key] = set()

            first_processing = _get_next_status(primary_stage) or first_success
            if first_processing and first_processing in linear_idx:
                end = linear_idx[first_processing]
                pre[key] = set(linear[:end])
            else:
                pre[key] = set()

        defs.append(entry)

    return {
        "order": order_keys,
        "defs": defs,
        "past": past,
        "pre": pre,
        "linear_order": linear,
    }


def _legacy_pipeline_stages() -> Dict[str, Any]:
    """Pipeline view 未配置时的硬编码回退（与 api/requirements.py 原值等价）"""
    return {
        "order": ["requirement_analysis", "architecture", "development", "testing", "merge_develop"],
        "defs": [
            {"key": "requirement_analysis", "name": "需求分析", "icon": "📋",
             "synthetic": "requirement_status", "in_statuses": []},
            {"key": "architecture", "name": "架构设计", "icon": "🏗️",
             "sop_stages": ["architecture"],
             "in_statuses": ["architecture_in_progress", "architecture_done"]},
            {"key": "development", "name": "开发实现", "icon": "💻",
             "sop_stages": ["development", "acceptance", "rework"],
             "in_statuses": ["development_in_progress", "development_done",
                             "acceptance_passed", "acceptance_rejected"]},
            {"key": "testing", "name": "测试验证", "icon": "🧪",
             "sop_stages": ["testing", "fix_issues"],
             "in_statuses": ["testing_in_progress", "testing_done", "testing_failed"]},
            {"key": "merge_develop", "name": "合入Develop", "icon": "🔀",
             "synthetic": "merge", "in_statuses": []},
        ],
        "past": {
            "architecture": {"architecture_done", "development_in_progress", "development_done",
                             "acceptance_passed", "acceptance_rejected", "testing_in_progress",
                             "testing_done", "testing_failed", "deploying", "deployed"},
            "development": {"development_done", "acceptance_passed", "acceptance_rejected",
                            "testing_in_progress", "testing_done", "testing_failed",
                            "deploying", "deployed"},
            "testing": {"testing_done", "deploying", "deployed"},
        },
        "pre": {
            "architecture": {"pending"},
            "development": {"pending", "architecture_in_progress", "architecture_done"},
            "testing": {"pending", "architecture_in_progress", "architecture_done",
                        "development_in_progress", "development_done",
                        "acceptance_passed", "acceptance_rejected"},
        },
        "linear_order": [],
    }
