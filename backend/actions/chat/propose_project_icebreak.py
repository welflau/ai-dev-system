"""兼容原聊天动作的入口；方向卡构造和写入也供项目创建流程使用。"""
import database
from project_icebreak import _inspect_existing_repo, build_icebreak_payload, persist
from runtime_facade import chat_api


async def persist_project_icebreak(project_id, name, description="", traits=None, tech_stack="", repo_path=None):
    return await persist(database.db, chat_api()._save_chat_message, project_id, name, description, traits, tech_stack, repo_path)
