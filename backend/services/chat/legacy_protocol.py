"""兼容旧版 [ACTION:...] 回复。文档块优先，普通回复只执行第一个匹配块。"""
import json
import logging
import re

logger = logging.getLogger("api.chat")
_DOCUMENT = re.compile(r"\[ACTION:GENERATE_DOCUMENT\]\s*(.*?)\s*\[/ACTION\]", re.S)
_GENERAL = re.compile(r"\[ACTION:(\w+)\]\s*(\{.*?\})\s*\[/ACTION\]", re.S)


def clean_action_tags(response: str) -> str:
    # 第二步清除 token 截断留下的半个动作。
    text = re.sub(r"\[ACTION:\w+\].*?\[/ACTION\]", "", response, flags=re.S)
    return re.sub(r"\[ACTION:\w+\].*$", "", text, flags=re.S).strip()


def try_fix_json(raw: str) -> dict | None:
    """兼容旧回复中的中文引号、缺失引号或仅可恢复的标题。"""
    cleaned = raw.replace("“", '\\"').replace("”", '\\"').replace("‘", "\\'").replace("’", "\\'")
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    pairs = dict(re.findall(r'"(\w+)"\s*:\s*"((?:[^"\\]|\\.)*)(?:"|$)', raw))
    if not pairs:
        pairs = dict(re.findall(r'"(\w+)"\s*:\s*"([^}]*?)"\s*[,}]', raw))
    if "title" in pairs or "name" in pairs:
        return pairs
    fixed = re.sub(r':\s*"(.*?)"\s*([,}])',
                   lambda m: ': "{}" {}'.format(m[1].replace('"', ''), m[2]), raw)
    try:
        return json.loads(fixed)
    except json.JSONDecodeError:
        return None


def _document_fields(raw):
    header, sep, content = raw.partition("---")
    if not sep:
        try:
            fields = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return fields if isinstance(fields, dict) and fields else None
    fields = {"filename": "", "title": "", "content": content.strip()}
    for line in header.splitlines():
        key, sep, value = line.strip().partition(":")
        if sep and key.lower() in ("filename", "title"):
            fields[key.lower()] = value.strip()
    return fields if fields["filename"] and fields["content"] else None


async def execute(project_id, response, resolve):
    doc = _DOCUMENT.search(response)
    if doc:
        tag, fields = "GENERATE_DOCUMENT", _document_fields(doc[1])
        if fields is None:
            return None
    else:
        match = _GENERAL.search(response)
        if not match:
            return None
        tag, raw = match.groups()
        try:
            fields = json.loads(raw)
        except json.JSONDecodeError:
            fields = try_fix_json(raw)
            if not isinstance(fields, dict) or not fields:
                logger.warning("无法解析聊天动作数据: %s", tag)
                return None
    action = resolve(tag)
    if action is None:
        logger.warning("未知操作类型: %s", tag)
        return None
    # 路由选定的项目是唯一可信来源；模型产生的字段不能替换它。
    result = await action.run({**fields, "project_id": project_id})
    if not doc and not result.success:
        logger.warning("ACTION %s 失败: %s", tag, result.error)
        return None
    return result.data
