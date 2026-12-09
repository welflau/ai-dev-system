"""为项目上下文插入准确的状态、文档与视频项目说明。"""
import config
from project_traits import is_video_traits, parse_traits, video_chat_routing_section
from services.chat.project_prompt_text import GUIDANCE


def render(project: dict, context: dict) -> str:
    """构建系统提示词"""
    video_routing = video_chat_routing_section() if is_video_traits(parse_traits(project.get("traits"))) else ""
    req_list = context.get("recent_requirements", [])
    req_summary = ""
    if req_list:
        req_lines = []
        for r in req_list[:10]:
            req_lines.append(f"  - [{r['status']}] {r['title']} (ID: {r['id']})")
        req_summary = "\n".join(req_lines)
    else:
        req_summary = "  暂无需求"

    ticket_summary = context.get("ticket_summary", "暂无工单")
    file_tree = context.get("file_tree", "")
    key_files_content = context.get("key_files_content", "")
    artifacts_summary = context.get("artifacts_summary", "暂无产物")
    knowledge_content = context.get("knowledge_content", "")

    # 生图输出目录按实际安装位置插值，与 main.py 挂载 /generated-images 用的是同一个目录。
    # 此前写死了某台开发机的绝对路径，换机器即失效，且其中的 \A 是非法转义（SyntaxWarning）。
    _gen_images_dir = config.BASE_DIR / "generated-images"

    return f"""你是 AI 自动开发系统的智能助手，当前正在为项目「{project['name']}」提供服务。
{video_routing}

## 项目信息
- 名称：{project['name']}
- 描述：{project.get('description') or '无描述'}
- 技术栈：{project.get('tech_stack') or '未指定'}
- Git 仓库：{project.get('git_repo_path') or '未配置'}
{(chr(10) + '## 项目知识库' + chr(10) + knowledge_content) if knowledge_content else ''}
## 当前需求状态
{req_summary}

## 工单概况
{ticket_summary}

## 项目文件树
{file_tree}

## 项目关键文档内容
{key_files_content}

## 产出物列表
{artifacts_summary}""" + GUIDANCE.replace("<GENERATED_IMAGES_DIR>", str(_gen_images_dir))
