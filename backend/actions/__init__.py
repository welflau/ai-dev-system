"""
Actions — Agent 能力池（可复用）
使用 ActionNode 实现结构化输出（移植自 MetaGPT）
"""
from llm.calls import ModelClient, bind_model
from actions.base import ActionBase, ActionResult
from actions.host_operations import install_host_operations
from actions.builtin_factories import install_builtin_tools
from actions.legacy_chat import install_legacy_resolver
from actions.chat.legacy_handlers import resolve_legacy_action

# API、命令行、独立插件查询都通过 actions 包取得 Action 协议，共用同一组宿主工厂。
install_builtin_tools()
install_legacy_resolver(resolve_legacy_action)

from actions.action_node import ActionNode
from actions.schemas import ArchitectureOutput, DevOutput, ReviewOutput, TestReviewOutput, DecomposeOutput
from actions.design_architecture import DesignArchitectureAction
from actions.write_code import WriteCodeAction
from actions.self_test import SelfTestAction
from actions.acceptance_review import AcceptanceReviewAction
from actions.code_review import CodeReviewAction
from actions.decompose import DecomposeAction
from actions.plan_code_change import PlanCodeChangeAction
from actions.summarize_code import SummarizeCodeAction

ACTION_REGISTRY = {
    "design_architecture": DesignArchitectureAction,
    "write_code": WriteCodeAction,
    "self_test": SelfTestAction,
    "acceptance_review": AcceptanceReviewAction,
    "code_review": CodeReviewAction,
    "decompose": DecomposeAction,
    "plan_code_change": PlanCodeChangeAction,
    "summarize_code": SummarizeCodeAction,
}


def get_action(name: str, *, llm_client: ModelClient | None = None) -> ActionBase:
    cls = ACTION_REGISTRY.get(name)
    if cls:
        return bind_model(cls(), llm_client)
    raise ValueError(f"未知 Action: {name}")


def list_actions():
    return [{"name": name, "description": cls().description} for name, cls in ACTION_REGISTRY.items()]


def _server_action(name):
    # 此处为宿主装配，只有 HTTP 编排发起操作时才需要加载相应实现。
    if name == "create_project":
        from actions.chat.create_project import CreateProjectAction
        return CreateProjectAction()
    if name == "competitor_analysis":
        from actions.chat.competitor_analysis import CompetitorAnalysisAction
        return CompetitorAnalysisAction()
    if name == "resume_requirement":
        from actions.chat.resume_requirement import ResumeRequirementAction
        return ResumeRequirementAction()
    from actions.chat.pause_requirement import PauseRequirementAction, PauseRequirementsBatchAction
    return {"pause_requirement": PauseRequirementAction, "pause_requirements_batch": PauseRequirementsBatchAction}[name]()


install_host_operations(ACTION_REGISTRY, _server_action)
