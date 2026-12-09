"""Extract structured output from a response containing prose or Markdown."""
import json
import re


def extract_json_value(text: str) -> tuple:
    """从可能夹杂前后散文或 markdown 围栏的文本中提取 JSON（dict 优先，其次 list）。
    返回 (parsed_obj, start_pos)；解析失败返回 (None, -1)。

    修复真实事故：原实现写的是
      `start = cleaned.find("[") if "[" in cleaned else cleaned.find("{")`
    只要 JSON 对象 `{ "files": {...}, "key_implementations": [...] }` 内部含有数组 `[`，
    `"[" in cleaned` 就为 True，于是从数组 `[` 截到 `]`，把外层 `{...}` 整个切碎，
    导致 WriteCodeAction 连续报 JSON 解析失败而触发 5 次 reject → blocked。
    """
    if not text:
        return None, -1
    s = text.strip()

    # 1. 若含 ```json ... ``` 围栏，优先尝试围栏内部
    for m in re.finditer(r"```(?:json)?\s*([\s\S]*?)```", s, re.IGNORECASE):
        inner = m.group(1).strip()
        if not inner:
            continue
        try:
            return json.loads(inner), m.start(1)
        except json.JSONDecodeError:
            pass

    # 2. 用 JSONDecoder.raw_decode 扫描所有 '{' 与 '[' 起点
    #    散文里可能偶发出现 '{'（如“首字节必须为 '{'”），raw_decode 遇到非法 JSON 会继续往后找。
    decoder = json.JSONDecoder()
    best_dict = (None, -1, -1)   # (obj, pos, span_len)
    best_list = (None, -1, -1)

    for idx, ch in enumerate(s):
        if ch not in ("{", "["):
            continue
        try:
            obj, end_idx = decoder.raw_decode(s, idx)
        except json.JSONDecodeError:
            continue
        span = end_idx - idx
        if isinstance(obj, dict):
            if span > best_dict[2]:
                best_dict = (obj, idx, span)
        elif isinstance(obj, list):
            if span > best_list[2]:
                best_list = (obj, idx, span)

    if best_dict[0] is not None:
        return best_dict[0], best_dict[1]
    if best_list[0] is not None:
        return best_list[0], best_list[1]
    return None, -1
