"""项目与全局聊天的请求和响应格式。"""
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, Field, model_validator


class ChatMessage(BaseModel):
    role: str = Field(..., description="消息角色: user / assistant / system")
    # content 可能是纯字符串，也可能是 Anthropic 多模态 block 列表（历史里带图片时前端会传 list）
    content: Union[str, List[Dict[str, Any]]] = Field(..., description="消息内容（字符串或多模态 block 列表）")


class ChatRequest(BaseModel):
    message: str = Field(default="", description="用户消息（纯图片时可为空）")
    history: Optional[List[ChatMessage]] = Field(default=None, description="历史消息（可选）")
    images: Optional[List[str]] = Field(default=None, description="图片列表，base64 data URL，如 data:image/png;base64,...")
    chat_session_id: Optional[str] = Field(default=None, description="v0.20 会话 ID")
    msg_group_key: Optional[str] = Field(default=None, description="（已废弃）分组 key 现由服务端生成并通过 turn_begin 事件下发，此字段仅为兼容旧前端保留")
    agent: Optional[str] = Field(default=None, description="@mention Agent 名称，如 DevAgent / TestAgent，注入 persona 并走流式路径")
    ticket_id: Optional[str] = Field(default=None, description="关联工单 ID（抽屉/看板聚焦时传入，供 Write Checkpoint）")

    @model_validator(mode="after")
    def _require_message_or_images(self):
        if not self.message.strip() and not self.images:
            raise ValueError("message 和 images 不能同时为空")
        return self


class ChatResponse(BaseModel):
    reply: str = Field(..., description="AI 回复")
    action: Optional[Dict[str, Any]] = Field(default=None, description="执行的操作信息")
    actions: Optional[List[Dict[str, Any]]] = Field(default=None, description="批量操作卡片（文档分析等场景）")


class GroupChatRequest(BaseModel):
    message: str = Field(default="", description="用户消息（纯图片时可为空）")
    agent: Optional[str] = Field(default=None, description="目标 Agent: DevAgent / TestAgent / OrchestratorAgent / ChatAssistant")
    history: Optional[List[ChatMessage]] = Field(default=None, description="历史消息（可选）")
    images: Optional[List[str]] = Field(default=None, description="图片 base64 列表")
    chat_session_id: Optional[str] = Field(default=None, description="会话 ID，用于消息持久化")

    @model_validator(mode="after")
    def _require_message_or_images(self):
        if not self.message.strip() and not self.images:
            raise ValueError("message 和 images 不能同时为空")
        return self


class GroupChatResponse(BaseModel):
    agent: str = Field(..., description="响应的 Agent 名称")
    reply: str = Field(..., description="AI 回复")
    emoji: str = Field(..., description="Agent 头像 emoji")
    color: str = Field(..., description="Agent 主题色")


class GroupChatAllResponse(BaseModel):
    replies: List[GroupChatResponse] = Field(..., description="所有 Agent 的回复列表")


class GroupBoardRequest(BaseModel):
    message: str = Field(default="", description="用户消息（纯图片时可为空）")
    images: Optional[List[str]] = Field(default=None, description="图片 base64 列表")
    chat_session_id: Optional[str] = Field(default=None, description="会话 ID，黑板与消息归属")
    rounds: int = Field(default=2, ge=1, le=3, description="[legacy] 交锋轮数（1=只发散，2=发散+交锋）")
    agents: Optional[List[str]] = Field(default=None, description="参与 Agent 列表，默认 Orchestrator/Dev/Test")
    mode: str = Field(default="pm", description="pm=PM 驱动循环（默认）| legacy=固定回合制")
    max_pm_decisions: int = Field(default=8, ge=2, le=20, description="[pm] PM 决策次数上限")
    max_agent_rounds: int = Field(default=4, ge=1, le=10, description="[pm] ask 发散轮数上限")
    force_ask_agent: Optional[str] = Field(default=None, description="[pm] 用户 @ 点名的 Agent，跳过 PM 决策直接带上下文提问")
    force_new_topic: bool = Field(default=False, description="[pm] 用户点亮「🆕 新话题」开关，强制把本条消息作为新话题")

    @model_validator(mode="after")
    def _require_message_or_images(self):
        if not self.message.strip() and not self.images:
            raise ValueError("message 和 images 不能同时为空")
        return self


class SaveToRepoRequest(BaseModel):
    filename: str = Field(..., description="文件路径，如 docs/note.md")
    content: str = Field(..., description="文件内容")
    session_id: Optional[str] = None


class ConfirmRequirementRequest(BaseModel):
    title: str
    description: str = ""
    priority: str = "medium"
    images: Optional[List[str]] = None
    material_ids: Optional[List[str]] = None
    paused: bool = False
    source_message_id: Optional[str] = None   # 创建该需求的 chat_messages.id
    source_session_id: Optional[str] = None   # 创建该需求的 chat_sessions.id


class ConfirmBugRequest(BaseModel):
    title: str
    description: str = ""
    priority: str = "high"
    requirement_id: Optional[str] = None
    images: Optional[List[str]] = None  # 已保存的图片 URL 列表


class ConfirmGenerateImageRequest(BaseModel):
    prompt: str
    engine: str = ""
    aspect_ratio: str = "1:1"
    image_size: str = "2K"
    message_id: Optional[str] = None
    session_id: Optional[str] = None


class ConfirmGenerateVideoRequest(BaseModel):
    prompt: str
    provider: str = "lightai"          # lightai / minimax_h3
    duration: float = 5                # 秒，4~15
    aspect_ratio: str = "16:9"         # 16:9 / 9:16 / 1:1 / 4:3 / 3:4 / 21:9
    resolution: str = "720p"           # 480p / 720p / 1080p（鼠鼠 H3 生效）
    use_image: bool = False            # 用会话里最近上传的图作首帧
    message_id: Optional[str] = None   # 确认卡所在消息；带上则与卡片状态同事务提交
    session_id: Optional[str] = None


class InstallLocalSkillRequest(BaseModel):
    source_path: str
    scope: str = "system"              # system / codebuddy
    name: str = ""
    overwrite: bool = False


class ConfirmCloseRequirementRequest(BaseModel):
    requirement_id: str
    reason: str = "用户通过聊天助手关闭"


class ActionStatePatchRequest(BaseModel):
    """v0.19.1 action state 持久化：前端点击卡片按钮成功后上报状态"""
    state: str = Field(..., pattern="^(pending|executed|cancelled)$")
    result: Optional[Dict[str, Any]] = Field(default=None, description="执行产物摘要，可选")


class GlobalChatRequest(BaseModel):
    message: str = Field(..., min_length=1, description="用户消息")
    history: Optional[List[ChatMessage]] = Field(default=None, description="历史消息（可选）")
    images: Optional[List[str]] = Field(default=None, description="图片列表，base64 data URL")
    session_id: Optional[str] = Field(default=None, description="思考日志 SSE session ID（可选）")
    chat_session_id: Optional[str] = Field(default=None, description="v0.20 多会话 session ID")
    msg_group_key: Optional[str] = Field(default=None, description="（已废弃）见 ChatRequest.msg_group_key")
    agent: Optional[str] = Field(default=None, description="@mention Agent 名称，注入 persona 并走流式路径")


class GlobalChatResponse(BaseModel):
    reply: str = Field(..., description="AI 回复")
    action: Optional[Dict[str, Any]] = Field(default=None, description="执行的操作信息")
    actions: Optional[List[Dict[str, Any]]] = Field(default=None, description="批量操作卡片（文档分析等场景）")


class LocalPreviewRequest(BaseModel):
    path: str = Field(..., min_length=1)
    hints: List[str] = Field(default_factory=list, description="对话里出现过的绝对路径，用来给相对路径找根")


class ConfirmCreateProjectRequest(BaseModel):
    name: str = Field(..., min_length=1)
    description: str = Field(default="")
    tech_stack: str = Field(default="")
    git_remote_url: str = Field(default="")
    local_repo_path: str = Field(default="")
    traits: List[str] = Field(default_factory=list)              # v0.17
    preset_id: Optional[str] = Field(default=None)               # v0.17
    traits_confidence: Dict[str, Any] = Field(default_factory=dict)  # v0.17
    mode: str = Field(default="auto")                            # auto | manual
    extra_paths: List[Dict[str, Any]] = Field(default_factory=list)  # 多路径配置
    selected_packs: Optional[List[str]] = Field(default=None)    # 用户选中的 ConfigPack


class _GlobalMcpActionRequest(BaseModel):
    action: str
    data: dict = {}
    session_id: str = ""


class _McpActionRequest(BaseModel):
    action: str          # confirm_requirement | confirm_bug
    data: dict           # action 参数
