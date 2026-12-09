"""将工单的文本和媒体作为一批产物交付。

项目策略决定是否提交及推送；只有实际尝试失败的推送才生成诊断。
保留 TicketOrchestrator 转发入口以兼容阶段执行器及测试。
"""
from repositories import tickets as tickets_repo
import re
import logging
import time
from typing import Dict, Optional

from repositories import projects as project_repo
from git_manager import git_manager
from git_policy import policy_for

logger = logging.getLogger("orchestrator")

# 二进制媒体文件的 commit 消息标签。key 可以是 (agent, action) 或仅 agent。
# 这条通道被多个 Agent 复用（TestAgent 截图 / ArtistAgent 占位图），
# 不按来源区分会产出「[ArtistAgent] 测试截图」这种自相矛盾的提交记录。
MEDIA_COMMIT_LABELS = {
    ("TestAgent", "run_tests"):          "测试截图",
    ("TestAgent", "run_playtest"):       "Playtest 截图",
    ("ArtistAgent", "generate_assets"):  "资产占位图",
    "TestAgent":    "测试截图",
    "ArtistAgent":  "美术资产",
    "UEEditorAgent": "UE 编辑器截图",
}


def _sanitize_delivery_names(files):
    # === 强制将中文文件名转为英文（仅对非 docs/ 目录的代码文件）===
    # docs/ 下的 Markdown 文档保留中文名，方便人工阅读和知识库索引
    sanitized_files = {}
    for path, content in files.items():
        is_doc = path.startswith("docs/") and path.endswith(".md")
        if not is_doc and any(ord(c) > 127 for c in path):
            # 提取目录和扩展名
            parts = path.rsplit("/", 1)
            dir_part = parts[0] + "/" if len(parts) > 1 else ""
            filename = parts[-1]
            name, ext = (filename.rsplit(".", 1) if "." in filename else (filename, ""))
            # 去掉非 ASCII，保留英文数字下划线横线
            safe_name = re.sub(r'[^\x00-\x7f]', '', name).strip("_- ")
            if not safe_name:
                # 全是中文，用哈希替代
                safe_name = f"module_{abs(hash(name)) % 100000}"
            sanitized_files[f"{dir_part}{safe_name}.{ext}" if ext else f"{dir_part}{safe_name}"] = content
            logger.info("📝 文件名修正: %s → %s", path, list(sanitized_files.keys())[-1])
        else:
            sanitized_files[path] = content
    return sanitized_files


async def handle_git_files(
    orch, db,
    project_id: str,
    ticket_id: str,
    requirement_id: str,
    agent_name: str,
    action: str,
    result: Dict,
) -> Optional[Dict]:
    """从 Agent 结果中提取 files，写入 Git 仓库并提交"""
    if agent_name == "DevAgent" and result.get("status") in {"error", "development_failed"}:
        return None  # diagnostics remain in the run result; failed candidates are not deliveries
    files = result.get("files", {})
    if not isinstance(files, dict) or not (files or result.get("_media_files")):
        return None

    files = _sanitize_delivery_names(files)
    result["files"] = files  # 回写，确保后续产物记录也用修正后的路径

    start_time = time.time()

    # 确保仓库已初始化
    project = await project_repo.get_project(db, project_id)
    if project:
        # 恢复自定义仓库路径映射（防止重启后丢失）
        repo_path = project.get("git_repo_path")
        if repo_path and project_id not in git_manager._custom_paths:
            from git_manager import PROJECTS_DIR
            default_path = str(PROJECTS_DIR / project_id)
            if repo_path != default_path:
                git_manager.set_project_path(project_id, repo_path)

    policy = policy_for(project)
    if policy.commits and not git_manager.repo_exists(project_id):
        if project:
            await git_manager.init_repo(project_id, project["name"], project.get("description", ""))

    # 构建有意义的 commit message
    ticket = await tickets_repo.title_row(db, ticket_id)
    ticket_title = ticket["title"] if ticket else ticket_id
    file_names = ", ".join(f.split("/")[-1] for f in list(files.keys())[:3])
    if len(files) > 3:
        file_names += f" +{len(files)-3}"
    action_labels = {
        "design_architecture": "架构设计",
        "develop": "开发",
        "rework": "返工",
        "fix_issues": "修复",
        "acceptance_review": "验收",
        "run_tests": "测试",
    }
    action_label = action_labels.get(action, action)
    commit_msg = f"[{agent_name}] {action_label}: {ticket_title} ({file_names})"

    media = result.pop("_media_files", {})
    if media:
        label = MEDIA_COMMIT_LABELS.get((agent_name, action), MEDIA_COMMIT_LABELS.get(agent_name, "媒体"))
        commit_msg += f" · {label} {len(media)} 项"
    git_result = await git_manager.deliver(project_id, files, commit_msg, policy=policy,
                                           author=agent_name, media=media, sanitize=True)
    # 记录命令：写入文件
    step = 0
    for file_path in files.keys():
        await orch._record_command(
            project_id, ticket_id, requirement_id, agent_name, action,
            step, "write_file", f"写入文件: {file_path}", "success"
        )
        step += 1

    # 记录当前分支名到 git_result
    if git_result:
        try:
            current_branch = await git_manager.get_current_branch(project_id)
            git_result["branch"] = current_branch
        except Exception:
            pass

    elapsed = int((time.time() - start_time) * 1000)

    # 记录命令：git commit
    if git_result and git_result.get("commit_hash"):
        await orch._record_command(
            project_id, ticket_id, requirement_id, agent_name, action,
            step, "git_commit",
            f"git commit -m \"{commit_msg}\" → {git_result['commit_hash']}",
            "success", elapsed
        )
        step += 1

        # 记录命令：git push
        if git_result.get("pushed"):
            await orch._record_command(
                project_id, ticket_id, requirement_id, agent_name, action,
                step, "git_push", "git push", "success"
            )
        elif git_result.get("push_attempted"):
            # push 失败：git_manager 已按原因分类并推送可执行的修复卡
            status = git_manager.get_last_push_status(project_id) or {}
            push_err_msg = (
                f"{agent_name}.{action} {status.get('title') or 'git push 失败'}。"
                f"{status.get('summary') or '代码已 commit 但未推送到远端。'}"
                f" 工单: {(ticket_id or '')[-8:] or '(需求级)'}。"
                f"{status.get('next_step') or ''}"
            )
            logger.warning("⚠️ %s", push_err_msg)
            await orch._log(
                project_id, requirement_id, ticket_id, agent_name,
                "git_push_failed", None, None, push_err_msg, "warn",
            )

        # 自动部署 dev 环境（Agent 完成文件提交后）
        if agent_name in ("DevAgent", "ArchitectAgent"):
            try:
                import runtime_facade
                await runtime_facade.agents_deploy().DeployAgent.deploy_env(project_id, "dev")
            except Exception as de:
                logger.warning("Dev 环境自动部署失败: %s", de)

    return git_result
