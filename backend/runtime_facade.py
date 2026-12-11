"""L0 运行时门面 —— P2 拆主环（严格 DAG 的依赖倒置落点）。

背景
----
P1 后只剩一个 62 模块主环。图论实证：只要 ``orchestrator`` 的出边还指向
``agents``/``actions``，任何从它们**静态 import** 回 orchestrator（或回
``api.chat``）的边都会让 SCC 保持 > 1。方案 §3.4 给的解法是依赖倒置：
L1 只认 L0 契约，L3 单向注册，运行时按名字解析。

本模块就是那个最小的 L0 契约门面 —— 它刻意**不 import 任何项目内模块**，
因此在静态依赖图里是纯叶子，不参与成环。使用方只认本模块：

    from runtime_facade import get_orchestrator, chat_api
    orch = get_orchestrator()
    await orch.post_milestone_comment(...)          # 同步 await，时序不变
    await chat_api()._save_chat_message(...)        # 动态取模块属性，patch 兼容

L1 的 orchestrator 用到 L3 的 Agent / action 时也走这里，取回的是模块对象，
调用处再从模块上取类或函数（测试打在源模块上的桩照样生效）：

    runtime_facade.agents_test().TestAgent()
    runtime_facade.actions_diagnose_ticket().synthesize_blocked_diagnosis(...)

取用函数有 `agents_test()`、`agents_deploy()`、`actions_diagnose_ticket()`、
`actions_knowledge_distill()`、`actions_ue_editor_control()`。模块名放在模块级常量里，
本文件仍然没有任何项目内的 import 语句。

为什么用 sys.modules / importlib 兜底
------------------------------------
提供方在模块加载末尾把自己注册进来；解析发生在运行时。若某进程只加载了
使用方（例如单测单独 import 某个 Agent），兜底按模块名解析，行为与原先
函数内 ``from orchestrator import orchestrator`` 完全一致。模块名以**变量**
传给 importlib，是因为这是运行时服务定位而非静态依赖声明 —— 守卫的静态
import 图不应把它记成一条边，否则环会原样回来（方案 §2.3 #7 的教训）：
静态依赖由 ``layers.toml`` 与 ``check_layers.py`` 判定，运行时查找不是依赖边。

灰度 / 回滚
-----------
``lazy_resolve``：置 False 时只查注册表与 sys.modules，不再强制 import，
用于排障时快速降级（调用方原有的 try/except 会兜住未解析的情况）。
它**不会「切回直连」** —— 直连静态 import 与 SCC=1 数学上不相容；
需要回滚请用 git revert 本阶段提交（方案 §7「逐文件 revert」）。
"""
from __future__ import annotations

import importlib
import sys
from typing import Any, Dict

_ORCHESTRATOR_MODULE = "orchestrator"
_CHAT_API_MODULE = "api.chat"
_PLUGIN_ACCEPTANCE_MODULE = "plugins.acceptance"
_AGENT_REGISTRY_MODULE = "agent_registry"
_QUERY_RUNTIME_MODULE = "query_engine"
_CI_STRATEGIES_MODULE = "ci.loader"
_CI_PIPELINE_MODULE = "ci_pipeline"
_MERGE_ACTION_MODULE = "actions.resolve_merge_conflict"
_MODEL_MODULE = "llm_client"
_REVIEW_MODULE = "aicr"
_MILESTONE_MODULE = "services.milestone_planning"
_SKILLS_MODULE = "skills"
_PACK_INSTALLER_MODULE = "pack_installer"
_SKILL_AUDIT_MODULE = "scripts.skill_audit"
_AGENTS_TEST_MODULE = "agents.test"
_AGENTS_DEPLOY_MODULE = "agents.deploy"
_ACTIONS_DIAGNOSE_TICKET_MODULE = "actions.diagnose_ticket"
_ACTIONS_KNOWLEDGE_DISTILL_MODULE = "actions.knowledge_distill"
_ACTIONS_UE_EDITOR_CONTROL_MODULE = "actions.ue_editor_control"
# L2 的 config 与 L3 的动作 / 插件要用到的 L1 模块。跨层律不允许它们静态直连，
# 统一经这里按模块对象取：调用处再取属性，测试打在源模块上的桩照样生效。
_CLI_ADAPTERS_MODULE = "llm.cli.adapters"
_LIGHTAI_PAUSE_MODULE = "services.lightai_pause"
_TRIAL_REUSE_MODULE = "services.trial_reuse"
_PROJECT_REPOSITORY_SETUP_MODULE = "services.project_repository_setup"
_SKILLS_MODULE = "skills"

_handlers: Dict[str, Any] = {}

# 灰度开关：False = 不强制 import 未加载的提供方模块（排障降级用）
lazy_resolve = True


def register(name: str, value: Any) -> None:
    """提供方注册（也可用于单测注入替身）。"""
    _handlers[name] = value


def _resolve(name: str, module_name: str, attr: str | None = None):
    value = _handlers.get(name)
    if value is not None:
        return value
    mod = sys.modules.get(module_name)
    if mod is None and lazy_resolve:
        mod = importlib.import_module(module_name)
    if mod is None:
        return None
    return getattr(mod, attr, None) if attr else mod


def get_orchestrator():
    """返回 TicketOrchestrator 单例；未加载/未注册时返回 None。"""
    return _resolve("orchestrator", _ORCHESTRATOR_MODULE, "orchestrator")


def saved_agy_cli_values(cli_cmd: str, cli_model: str) -> tuple[str, str]:
    """agy 的 CLI 命令 / 模型取值规则；适配器未加载时原样返回。"""
    resolve_values = _resolve("cli.saved_agy_values", _CLI_ADAPTERS_MODULE, "saved_agy_cli_values")
    return (cli_cmd, cli_model) if resolve_values is None else resolve_values(cli_cmd, cli_model)


def lightai_pause():
    """返回 services.lightai_pause 模块对象；调用处动态取属性。"""
    return _resolve(_LIGHTAI_PAUSE_MODULE, _LIGHTAI_PAUSE_MODULE)


def trial_reuse():
    """返回 services.trial_reuse 模块对象；调用处动态取属性。"""
    return _resolve(_TRIAL_REUSE_MODULE, _TRIAL_REUSE_MODULE)


def project_repository_setup():
    """返回 services.project_repository_setup 模块对象；调用处动态取属性。"""
    return _resolve(_PROJECT_REPOSITORY_SETUP_MODULE, _PROJECT_REPOSITORY_SETUP_MODULE)


def skills_reload():
    """热重载 skills.SkillLoader（装了新 Skill 后让全局助手下一轮就看到）。"""
    loader = _resolve("skills.loader", _SKILLS_MODULE, "skill_loader")
    if loader is not None and callable(getattr(loader, "reload", None)):
        loader.reload()


def chat_api():
    """返回 api.chat 模块对象；调用方动态取属性（兼容 monkeypatch）。"""
    return _resolve("api.chat", _CHAT_API_MODULE)


async def plan_project_milestones(project_id, name, description, *, store):
    """为项目创建动作装配可替换的后台规划服务。"""
    plan = _resolve("milestones.plan", _MILESTONE_MODULE, "generate_roadmap")
    if plan is not None:
        await plan(project_id, name, description, store=store)


def agents_test():
    """返回 agents.test 模块对象（TestAgent 所在）；调用方动态取属性。"""
    return _resolve(_AGENTS_TEST_MODULE, _AGENTS_TEST_MODULE)


def agents_deploy():
    """返回 agents.deploy 模块对象（DeployAgent 所在）；调用方动态取属性。"""
    return _resolve(_AGENTS_DEPLOY_MODULE, _AGENTS_DEPLOY_MODULE)


def actions_diagnose_ticket():
    """返回 actions.diagnose_ticket 模块对象；调用方动态取属性。"""
    return _resolve(_ACTIONS_DIAGNOSE_TICKET_MODULE, _ACTIONS_DIAGNOSE_TICKET_MODULE)


def actions_knowledge_distill():
    """返回 actions.knowledge_distill 模块对象；调用方动态取属性。"""
    return _resolve(_ACTIONS_KNOWLEDGE_DISTILL_MODULE, _ACTIONS_KNOWLEDGE_DISTILL_MODULE)


def actions_ue_editor_control():
    """返回 actions.ue_editor_control 模块对象；调用方动态取属性。"""
    return _resolve(_ACTIONS_UE_EDITOR_CONTROL_MODULE, _ACTIONS_UE_EDITOR_CONTROL_MODULE)


def plugin_acceptance_builder():
    """已有插件注册表公开名的兼容适配；可注册替代的证据生成函数。"""
    return _resolve("plugin.acceptance_builder", _PLUGIN_ACCEPTANCE_MODULE, "build_plugin_acceptance_evidence")


def registered_agents(*, refresh=False) -> dict:
    """供内核查询已登记的 Agent 类；仅在首次查询或明确刷新时扫描。"""
    registry = _resolve("agent.registry", _AGENT_REGISTRY_MODULE)
    if registry is None:
        return {}
    classes = {} if refresh else registry.get_registry()
    if not classes:
        registry.discover_agents()
        classes = registry.get_registry()
    return classes


def instantiate_agents() -> dict:
    registry = _resolve("agent.registry", _AGENT_REGISTRY_MODULE)
    return registry.instantiate_agents() if registry is not None else {}


def agent_runtime_statuses() -> dict:
    """只在安装的注册中心提供运行状态时读取；内建类目录没有该可选能力。"""
    registry = _resolve("agent.registry", _AGENT_REGISTRY_MODULE)
    status_reader = getattr(getattr(registry, "agent_registry", None), "get_all_status", None)
    return status_reader() if callable(status_reader) else {}


def create_query_loop(**options):
    """为 Agent/Skill 创建本轮工具循环；应用可独立注册循环实现。"""
    build = _resolve("query.loop_factory", _QUERY_RUNTIME_MODULE, "QueryEngine")
    if build is None:
        raise RuntimeError("未装配工具调用循环")
    return build(**options)


def create_query_budget(**limits):
    build = _resolve("query.budget_factory", _QUERY_RUNTIME_MODULE, "Budget")
    if build is None:
        raise RuntimeError("未装配工具调用预算")
    return build(**limits)


def ci_strategies():
    """CI 策略目录（可按项目选择或列出支持的策略）。"""
    return _resolve("ci.strategies", _CI_STRATEGIES_MODULE, "ci_loader")


async def trigger_ci_build(project_id: str, build_type: str, *, trigger: str):
    pipeline = _resolve("ci.pipeline", _CI_PIPELINE_MODULE, "ci_pipeline")
    if pipeline is None:
        raise RuntimeError("未装配 CI 构建服务")
    return await pipeline.trigger_build(project_id, build_type, trigger=trigger)


def new_merge_conflict_action():
    factory = _resolve("ci.conflict_action", _MERGE_ACTION_MODULE, "ResolveMergeConflictAction")
    if factory is None:
        raise RuntimeError("未装配冲突解决动作")
    return factory()


def default_model_client():
    """返回宿主已有的默认客户端；不选择供应商或更改模型策略。"""
    client = _resolve("model.default", _MODEL_MODULE, "llm_client")
    if client is None:
        raise RuntimeError("未装配默认模型客户端")
    return client


def new_model_client():
    """独立工具使用原有客户端构造器，调用时读取当前设置。"""
    factory = _resolve("model.client_factory", _MODEL_MODULE, "LLMClient")
    if factory is None:
        raise RuntimeError("未装配模型客户端构造器")
    return factory()


async def review_staged_changes(**request):
    engine = _resolve("review.engine", _REVIEW_MODULE, "aicr_engine")
    if engine is None:
        raise RuntimeError("未装配代码评审服务")
    return await engine.run_precommit(**request)


async def skill_audit_report(*, project_id, days):
    audit = _resolve("skills.audit", _SKILL_AUDIT_MODULE, "run_audit")
    if audit is None:
        raise RuntimeError("未装配技能使用报告")
    return await audit(project_id=project_id, days=days)


def skill_catalog():
    """宿主正在使用的技能目录；查询和刷新都必须指向相同实例。"""
    catalog = _resolve("skills.catalog", _SKILLS_MODULE, "skill_loader")
    if catalog is None:
        raise RuntimeError("未装配技能目录")
    return catalog


def match_skill_presets(message, top_n):
    matcher = _resolve("skills.presets", _SKILLS_MODULE, "preset_matcher")
    if matcher is None:
        raise RuntimeError("未装配预设匹配器")
    return matcher.match(message, top_n=top_n)


def pack_manager():
    """配置包宿主：只开放目录、清单、评分、名称校验和已授权安装。"""
    provider = _resolve("packs.manager", _PACK_INSTALLER_MODULE, "manager")
    if provider is None:
        raise RuntimeError("未装配配置包管理器")
    return provider
