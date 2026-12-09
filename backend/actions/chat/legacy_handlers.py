"""旧版聊天文本协议的封闭动作表，不参与插件扫描或现代助手工具发现。"""
from functools import cache


@cache
def _handlers():
    # 首次请求旧动作时加载；导入包本身不需要初始化具体动作。
    from .confirm_requirement import ConfirmRequirementAction, ConfirmDirectTicketAction
    from .confirm_bug import ConfirmBugAction
    from .generate_image import GenerateImageAction
    from .create_requirement import CreateRequirementAction
    from .pause_requirement import PauseRequirementAction
    from .resume_requirement import ResumeRequirementAction
    from .close_requirement import CloseRequirementAction
    from .generate_document import GenerateDocumentAction
    from .git_log import GitLogAction
    from .git_list_branches import GitListBranchesAction
    from .git_switch_branch import GitSwitchBranchAction
    from .git_read_file import GitReadFileAction
    from .git_merge import GitMergeAction
    return {
        "CONFIRM_REQUIREMENT": ConfirmRequirementAction,
        "CONFIRM_DIRECT_TICKET": ConfirmDirectTicketAction,
        "CONFIRM_BUG": ConfirmBugAction,
        "GENERATE_IMAGE": GenerateImageAction,
        "CREATE_REQUIREMENT": CreateRequirementAction,
        "PAUSE_REQUIREMENT": PauseRequirementAction,
        "RESUME_REQUIREMENT": ResumeRequirementAction,
        "CLOSE_REQUIREMENT": CloseRequirementAction,
        "GENERATE_DOCUMENT": GenerateDocumentAction,
        "GIT_LOG": GitLogAction,
        "GIT_LIST_BRANCHES": GitListBranchesAction,
        "GIT_SWITCH_BRANCH": GitSwitchBranchAction,
        "GIT_READ_FILE": GitReadFileAction,
        "GIT_MERGE": GitMergeAction,
    }


def resolve_legacy_action(tag):
    cls = _handlers().get(tag)
    return cls() if cls else None
