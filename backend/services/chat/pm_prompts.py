"""群聊主持人的话题、决策与收尾提示。"""
from .blackboard_sections import board_snapshot_text


def goal_prompt(pm_cfg: dict, project: dict, message: str, current_topic: str = "",
                    earlier_titles: list = None) -> str:
    cur = f"## 当前话题\n{current_topic}\n" if current_topic else "## 当前话题\n（无，这是本场讨论的第一条消息）\n"
    earlier = ""
    if earlier_titles:
        lst = "\n".join(f"  - {t}" for t in earlier_titles[-8:])
        earlier = f"\n## 更早的话题分支（可 resume 回去）\n{lst}\n"
    return f"""{pm_cfg['persona']}

## 当前项目：{project.get('name', '')}
- 描述：{project.get('description') or '无'}

{cur}{earlier}
## 用户刚发来的消息
{message}

## 你的任务：先判断话题归属，再提炼讨论目标
1. topic_relation 三选一：
   - continue：这条消息是**当前话题**的追问/延续（如"那这个方案呢？""明白吗？"）
   - resume：这条消息在追问**更早的某个话题分支**（topic_title 必须填那个分支的标题原文）
   - new：全新话题（topic_title 填新话题简短标题）
2. goal / acceptance_criteria：continue 时可省略；new/resume 时给出该话题的讨论目标与 2~4 条
   验收点（每条 ≤20 字，简洁）
3. participants：建议参与讨论的 Agent（从 OrchestratorAgent / DevAgent / TestAgent 中选）

措辞注意：这是一次围绕某个话题的技术讨论，全文不要出现"会议"字样。

只输出 JSON，不要 markdown：
{{"topic_relation":"continue|resume|new", "topic_title":"...", "goal":"...", "acceptance_criteria":["...","..."], "participants":["OrchestratorAgent","DevAgent","TestAgent"]}}"""


def _discussion_context(board: dict, transcript: list[str]) -> str:
    """决策和收尾使用同一份有界公开上下文。"""
    parts = []
    goal = board.get("goal")
    if goal and goal.get("goal"):
        parts.append(f"## 讨论目标\n{goal['goal']}")
        ac = goal.get("acceptance_criteria") or []
        if ac:
            parts.append("验收点：\n" + "\n".join(f"  - {c}" for c in ac))
    parts.append("## 黑板当前状态\n" + board_snapshot_text(board))
    summaries = board.get("summary") or []
    if summaries:
        recent = summaries[-5:]
        parts.append("## 讨论小结（最近）\n" + "\n".join(
            f"  - [{s.get('author', '?')}] {s.get('content', '')}" for s in recent if isinstance(s, dict)
        ))
    if transcript:
        parts.append("## 最近发言\n" + "\n".join(transcript[-6:]))
    return "\n\n".join(parts)


def state_view(board: dict, transcript: list[str], user_request: str, *, has_public_reply: bool = False) -> str:
    """在公开上下文后添加当前决策需要处理的用户请求。"""
    parts = [_discussion_context(board, transcript)]
    if user_request and not has_public_reply:
        parts.append(
            f"## 用户介入（最高优先级）\n{user_request}\n"
            "（这是用户刚刚提出的最新问题/要求，必须围绕它推进讨论："
            "若黑板现有内容尚未回应此介入，先 ask 相关成员获取针对该问题的观点；"
            "只有介入的问题已有针对性回应后才可 conclude。"
            "禁止无视介入、直接复述黑板里的旧结论收尾。）"
        )
    elif user_request:
        parts.append(f"## 本轮用户原题\n{user_request}\n"
                     "请对照成员的公开发言判断原题是否已获回应；仍有遗漏时继续追问。")
    return "\n\n".join(parts)


def closing_prompt(pm_cfg: dict, project: dict, board: dict, transcript: list[str]) -> str:
    return f"""{pm_cfg['persona']}

## 当前项目：{project.get('name', '')}

{_discussion_context(board, transcript)}

## 讨论已达上限
请针对用户的本轮请求，用已有材料直接写一段简短的 Markdown 收尾。区分已经确认的结论、
成员提出的建议和仍待核实的问题。如果原题尚未得到回答，明确写出缺少什么；
不要把旧小结或个别建议当作本轮共识。只输出给用户看的正文。"""


def decision_prompt(pm_cfg: dict, project: dict, state_view: str) -> str:
    return f"""{pm_cfg['persona']}

## 当前项目：{project.get('name', '')}

## 讨论状态
{state_view}

## 你的任务：决定下一步动作（三选一）
1. ask：向 targets（数组，空=全体）发问推进讨论；question 要具体、@ 指定成员征求其专业意见。
2. summarize：做阶段小结。summary **只写小结正文**（共识 / 分歧 / 未决项，分点列出），
   不要写"此外…""非本话题…"这类元描述或自我评价。
3. conclude：讨论已达成目标（验收点全部有结论）或分歧已定位且不影响结论，给出最终结论 conclusion。
   conclusion 也只写结论正文，不写元描述。

收敛判据：验收点全部有明确结论 **且** 本次用户介入的问题已有针对性回应 / 分歧已定位且不影响结论 / 连续发问无新增有效信息。
注意：不能用黑板和纪要里的旧结论代替对新问题的回答。结合本轮用户原题和最近发言决定是否还需 ask。

字段约定：reason 是给你的决策理由（简短）；summary / conclusion 是给用户看的正文，直接写内容。
排版：summary / conclusion 用 **Markdown**——代码/命令用 ```语言 代码块，路径与标识符用反引号，要点用列表。
措辞注意：这是一次围绕某个话题的技术讨论，全文不要出现"会议""结会"字样。

只输出 JSON，不要 markdown：
{{"action":"ask|summarize|conclude", "targets":["DevAgent"], "question":"...", "summary":"...", "conclusion":"...", "reason":"..."}}"""
