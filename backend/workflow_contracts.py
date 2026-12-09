"""工作流声明的纯数据协议：不扫描文件，不加载执行器或调用模型。"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("skills.executable_loader")

# 插件不能定义 Agent 类。x-workflow.agent 只能点名宿主已有的工单 Role。
# ChatAssistant 是会话 Role，不能接工单 stage。未知名字一律出局，
# 禁止静默造一个新 Agent 或悄悄退回 SkillAgent。
PIPELINE_HOST_AGENTS = frozenset({
    "ProductAgent",
    "PlannerAgent",
    "UXAgent",
    "ArtAgent",
    "ArtistAgent",
    "ArchitectAgent",
    "DevAgent",
    "TestAgent",
    "ReviewAgent",
    "DeployAgent",
    "UEEditorAgent",
    "SkillAgent",
})


def is_pipeline_host_agent(name: str) -> bool:
    return bool(name) and name in PIPELINE_HOST_AGENTS


# stage_id 命名规范：小写蛇形。它会直接变成 SOP stage.id 和状态名
# （{stage_id}_done / {stage_id}_failed），含连字符或大写会让状态名不一致。
_STAGE_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass
class ConsumeSpec:
    """一条 consumes 声明。

    mode 决定 injector 怎么把产物递给 LLM：
      path（默认）— 只给路径，让 LLM 用 read_file 自取。二进制和大文件唯一可行方式
      text        — 额外读全文塞 prompt（上限 8000 字符），小文件且必读时用
      both        — 同 text（保留字面量，语义等同）
    """
    kind: str
    required: bool = True
    mode: str = "path"

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind, "required": self.required, "mode": self.mode}


@dataclass
class ProduceSpec:
    """一条 produces 声明。glob 必须是 x-runner.outputs.globs 里的某一条 ——
    SkillRunner._collect_outputs 靠 {glob: kind} 反查给产出文件归类。"""
    kind: str
    glob: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind, "glob": self.glob}


@dataclass
class WorkflowSkill:
    """一个「自带工作流身份」的 skill。

    skill_id 与 stage_id 分开：前者是文件系统标识（目录名，可带连字符如
    `demo-outline`），后者是流程标识（SOP stage.id，必须蛇形如 `demo_outline`）。
    不强制相等是因为状态名由 stage_id 派生，而目录名习惯用连字符。
    """
    skill_id: str
    stage_id: str
    stage_name: str
    description: str = ""
    consumes: List[ConsumeSpec] = field(default_factory=list)
    produces: List[ProduceSpec] = field(default_factory=list)
    required_traits: Optional[Dict[str, Any]] = None
    required_ticket_type: Any = None
    priority: int = 50
    fanout: bool = False                        # 预留：阶段内扁出子工单
    pipeline_view_contrib: Optional[Dict[str, Any]] = None
    human_gate: bool = False
    # 宿主 Role 名。默认 SkillAgent。只影响 SOP 归属 / LLM agent_type /
    # inject_to 知识；执行引擎仍是 SkillRunner，见 orchestrator._execute_assigned_agent。
    agent: str = "SkillAgent"
    source_path: Optional[Path] = None

    @property
    def consume_kinds(self) -> List[str]:
        return [c.kind for c in self.consumes]

    @property
    def produce_kinds(self) -> List[str]:
        return [p.kind for p in self.produces]

    @property
    def required_consume_kinds(self) -> List[str]:
        return [c.kind for c in self.consumes if c.required]


def _parse_consumes(raw: Any) -> List[ConsumeSpec]:
    """支持简写 `- content_outline` 和全写 `- {kind: ..., required: false}`。"""
    out: List[ConsumeSpec] = []
    for item in (raw or []):
        if isinstance(item, str):
            out.append(ConsumeSpec(kind=item))
            continue
        if isinstance(item, dict) and item.get("kind"):
            mode = str(item.get("mode") or "path")
            if mode not in ("path", "text", "both"):
                logger.warning("consumes mode 非法 %r，退回 path", mode)
                mode = "path"
            out.append(ConsumeSpec(
                kind=str(item["kind"]),
                required=bool(item.get("required", True)),
                mode=mode,
            ))
            continue
        logger.warning("跳过无效 consumes 声明: %r", item)
    return out


def _parse_produces(raw: Any) -> List[ProduceSpec]:
    out: List[ProduceSpec] = []
    for item in (raw or []):
        if isinstance(item, str):
            out.append(ProduceSpec(kind=item))
            continue
        if isinstance(item, dict) and item.get("kind"):
            out.append(ProduceSpec(
                kind=str(item["kind"]), glob=str(item.get("glob") or ""),
            ))
            continue
        logger.warning("跳过无效 produces 声明: %r", item)
    return out


def parse_workflow_skill(
    skill_id: str, fm: Dict[str, Any], source_path: Optional[Path] = None,
) -> Optional[WorkflowSkill]:
    """从 frontmatter 解析 x-workflow 块。无声明或结构错 → None。

    结构错一律 ERROR 级 + 返回 None（该 skill 出局）。原因同 kinds.py 的三道闸：
    warning 没人看，静默降级等于没有校验 —— trait_taxonomy.yaml 就是这么漂的。
    """
    wf = fm.get("x-workflow") or fm.get("x_workflow")   # 容忍下划线写法
    if not isinstance(wf, dict):
        return None

    stage_id = str(wf.get("stage_id") or "").strip()
    if not stage_id:
        logger.error("❌ skill %s 的 x-workflow 缺 stage_id，出局", skill_id)
        return None
    if not _STAGE_ID_RE.match(stage_id):
        logger.error(
            "❌ skill %s 的 stage_id='%s' 不符合命名规范（小写蛇形 %s）—— "
            "它会直接变成 SOP stage.id 和状态名 %s_done，出局",
            skill_id, stage_id, _STAGE_ID_RE.pattern, stage_id,
        )
        return None

    try:
        priority = int(wf.get("priority", 50))
    except (TypeError, ValueError):
        logger.warning("skill %s 的 priority=%r 非整数，用默认 50",
                       skill_id, wf.get("priority"))
        priority = 50

    rt = wf.get("required_traits")
    if rt is not None and not isinstance(rt, dict):
        logger.error("❌ skill %s 的 required_traits 必须是映射，实际 %s，出局",
                     skill_id, type(rt).__name__)
        return None

    pvc = wf.get("pipeline_view_contrib")
    if pvc is not None and not isinstance(pvc, dict):
        logger.warning("skill %s 的 pipeline_view_contrib 非映射，忽略", skill_id)
        pvc = None

    raw_agent = wf.get("agent")
    if raw_agent is None or (isinstance(raw_agent, str) and not str(raw_agent).strip()):
        agent = "SkillAgent"
    elif not isinstance(raw_agent, str):
        logger.error(
            "❌ skill %s 的 x-workflow.agent 必须是字符串（宿主 Role 名），实际 %s，出局",
            skill_id, type(raw_agent).__name__,
        )
        return None
    else:
        agent = raw_agent.strip()
        if not is_pipeline_host_agent(agent):
            logger.error(
                "❌ skill %s 的 x-workflow.agent='%s' 不是已注册的宿主工单 Role，"
                "出局（允许：%s）。插件不能定义 Agent，未知名字也不会静默新建",
                skill_id, agent, ", ".join(sorted(PIPELINE_HOST_AGENTS)),
            )
            return None

    return WorkflowSkill(
        skill_id=skill_id,
        stage_id=stage_id,
        stage_name=str(wf.get("stage_name") or fm.get("name") or stage_id),
        description=str(wf.get("description") or fm.get("description") or ""),
        consumes=_parse_consumes(wf.get("consumes")),
        produces=_parse_produces(wf.get("produces")),
        required_traits=rt,
        required_ticket_type=wf.get("required_ticket_type"),
        priority=priority,
        fanout=bool(wf.get("fanout")),
        pipeline_view_contrib=pvc,
        human_gate=bool(wf.get("human_gate")),
        agent=agent,
        source_path=source_path,
    )
