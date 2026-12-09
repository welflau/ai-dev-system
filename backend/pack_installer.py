"""
ConfigPack Installer — 把 CLI 配置 Pack 安装到项目目录或用户主目录

安装范围（scope）：
  project（默认）→ <project_path>/.{cli}/packs/<pack_name>/...  项目级，与用户自己的文件隔离
  user           → Path.home()/.{cli}/...                       用户级，写入各 CLI 原生自扫的顶层目录
                    （如 ~/.codebuddy/skills/<id>/SKILL.md），一次安装对本机所有项目/所有 CLI 后端生效

Pack 目录约定：
  shared/          → 同时安装到 pack.json 声明的所有 CLI
    rules.md       → claude: 追加到 CLAUDE.md；其余: rules/{pack}.md（自动补 frontmatter）
    rules/*.md     → 各 CLI: rules/ 目录直接 copy
    commands/*.md  → 各 CLI: commands/ 目录直接 copy
    skills/*.md    → 各 CLI: skills/ 目录直接 copy
    agents/*.md    → 各 CLI: agents/ 目录直接 copy
    scripts/       → 各 CLI: scripts/ 目录直接 copy
    mcps/*.json    → claude: merge 到 settings.json mcpServers；其余: mcps/ 直接 copy
    hooks/*.json   → claude: merge 到 settings.json hooks；其余: hooks/ 直接 copy
  claude/          → 仅安装到 .claude/（Claude Code 专有格式）
  codebuddy/       → 仅安装到 .codebuddy/（Codebuddy 专有格式）
"""
from dataclasses import dataclass, field
import json
from repositories import pack_catalog
from repositories.pack_catalog import get_recommended_packs
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("pack_installer")

_PACKS_DIR = Path(__file__).parent / "config_packs"

# Pack 名称白名单：只允许 config_packs 下的简单目录名。
# install_pack 会把 pack_name 直接拼进 _PACKS_DIR / pack_name，若不校验，
# 传入 "../.." 或绝对路径可读到仓库外的 pack.json 并写用户主目录。
_PACK_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def is_valid_pack_name(pack_name: str) -> bool:
    """Pack 名称是否合法（仅简单目录名，无路径分隔符、无 ..、无绝对路径）。"""
    if not isinstance(pack_name, str) or not pack_name or len(pack_name) > 64:
        return False
    return bool(_PACK_NAME_RE.match(pack_name))


# 支持的 CLI 目标白名单。用户级安装会写入这些 CLI 各自的用户目录，
# 使 ADS 无论用哪个 CLI 后端都能原生扫到同一份 skill。
ALL_CLI_TARGETS = ("claude", "codebuddy", "cursor", "workbuddy")

# 模板变量白名单，只替换这些占位符
_TEMPLATE_VARS = {"project_name", "repo_path", "tech_stack", "git_remote"}

def list_packs() -> List[Dict[str, Any]]:
    return pack_catalog.list_packs(_PACKS_DIR)


def score_pack(pack_meta: Dict, project_traits: List[str]) -> Dict:
    """计算单个 pack 对项目 traits 的符合率。

    Returns:
        {
            "match_score": 0.0~1.0,   # 命中率
            "matched_traits": [...],   # 命中的 trait 列表
            "is_recommended": bool,    # 是否推荐（score > 0）
        }
    """
    auto_traits: List[str] = pack_meta.get("auto_traits") or []
    if not auto_traits:
        return {"match_score": 0.0, "matched_traits": [], "is_recommended": False}

    project_trait_set = set(project_traits or [])
    matched = [t for t in auto_traits if t in project_trait_set]
    score = round(len(matched) / len(auto_traits), 2)
    return {
        "match_score": score,
        "matched_traits": matched,
        "is_recommended": score > 0,
    }


def _render_template(content: str, ctx: Dict[str, str]) -> str:
    """替换白名单变量，其余占位符原样保留（Codebuddy {{.系统变量}} 不受影响）。"""
    for key in _TEMPLATE_VARS:
        content = content.replace("{{" + key + "}}", ctx.get(key, ""))
    return content


def _detect_cli_targets(project_path: str, pack_targets: List[str]) -> List[str]:
    """按 pack.json targets 字段过滤到受支持的 CLI，目录不存在时自动创建。

    project_path 保留在签名里以兼容既有调用方；目标集合由 pack.json 声明，
    不再按「本机是否存在该 CLI 目录」做探测（用户级安装时目录本来就不存在）。
    """
    return [t for t in pack_targets if t in ALL_CLI_TARGETS]


def _append_to_main_md(dst: Path, pack_name: str, content: str) -> None:
    """将 Pack 规则追加到主记忆文件（CLAUDE.md 或 CODEBUDDY.md），section 幂等。"""
    section = f"\n\n## Pack: {pack_name}\n\n{content.strip()}\n"
    if dst.exists():
        existing = dst.read_text(encoding="utf-8")
        if f"## Pack: {pack_name}" in existing:
            return  # 已安装，跳过
        dst.write_text(existing + section, encoding="utf-8")
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content.strip() + "\n", encoding="utf-8")


# 保留旧名称作为别名，兼容现有调用
_append_to_claude_md = _append_to_main_md


def _merge_json(dst: Path, new_data: Dict) -> None:
    """深度 merge JSON：只往里加新 key，已有 key 保留原值。"""
    existing: Dict = {}
    if dst.exists():
        existing = json.loads(dst.read_text(encoding="utf-8"))
    if not isinstance(existing, dict) or not isinstance(new_data, dict):
        raise ValueError("合并设置需要 JSON 对象")

    def _deep_merge(base: dict, extra: dict) -> dict:
        for k, v in extra.items():
            if k not in base:
                base[k] = v
            elif isinstance(base[k], dict) and isinstance(v, dict):
                _deep_merge(base[k], v)
        return base

    merged = _deep_merge(existing, new_data)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")


@dataclass
class _PackFiles:
    name: str
    description: str
    scope: str
    context: dict
    copied: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def install(self, source, root, target, shared=False):
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.errors.append(f".{target}/: 创建目录失败 ({exc})")
            return False
        before = len(self.copied)
        for src in sorted(source.rglob("*")):
            if src.is_dir():
                continue
            rel = src.relative_to(source)
            try:
                content = src.read_text(encoding="utf-8")
                if self.scope == "project":
                    content = _render_template(content, self.context)
                self.copied.append(self.write(rel, content, root, target, shared))
            except (OSError, ValueError) as exc:
                self.errors.append(f".{target}/{rel}: 安装失败 ({exc})")
        return len(self.copied) > before

    def write(self, rel, content, root, target, shared):
        prefix = ("~/" if self.scope == "user" else "") + f".{target}/"
        if shared and rel.parts == ("rules.md",):
            if target == "claude":
                _append_to_main_md(root / "CLAUDE.md", self.name, content)
                return prefix + "CLAUDE.md [追加]"
            if not content.startswith("---"):
                content = (f"---\nname: {self.name}\ndescription: {self.description}\n"
                           f"type: always\n---\n\n" + content)
            dst = root / "rules" / f"{self.name}.md"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(content, encoding="utf-8")
            return prefix + f"rules/{self.name}.md"

        section = {"mcps": "mcpServers", "hooks": "hooks"}.get(rel.parts[0])
        shared_json = shared and section and len(rel.parts) >= 2 and rel.suffix == ".json"
        if shared_json and target == "claude":
            _merge_json(root / "settings.json", {section: json.loads(content)})
            label = f"mcpServers.{rel.stem}" if section == "mcpServers" else section
            return prefix + f"settings.json [merge {label}]"

        if self.scope == "project" and not shared_json:
            root = root / "packs" / self.name
            prefix += f"packs/{self.name}/"
        dst = root / rel
        display = prefix + str(rel)
        if not shared_json and rel.name in ("CLAUDE.md", "CODEBUDDY.md"):
            _append_to_main_md(dst, self.name, content)
            return display + " [追加]"
        if not shared_json and rel.name in ("settings.json", "mcp.json"):
            _merge_json(dst, json.loads(content))
            return display + " [merge]"
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content, encoding="utf-8")
        return display


def install_pack(
    pack_name: str,
    project_path: str = "",
    project_ctx: Optional[Dict[str, str]] = None,
    scope: str = "project",
) -> Dict[str, Any]:
    """
    将指定 Pack 安装到项目目录（scope="project"）或用户主目录（scope="user"）。

    scope="project"：写到 <project_path>/.{cli}/packs/<pack_name>/...，与用户自己的文件隔离。
    scope="user"   ：写到 Path.home()/.{cli}/... 的顶层目录（CLI 原生自扫位置），
                     一次安装对本机所有项目、所有 CLI 后端生效；此时 project_path 被忽略。

    project_ctx 示例：
        {
            "project_name": "我的游戏",
            "repo_path": "D:/Projects/MyGame",
            "tech_stack": "UE5 / C++",
            "git_remote": "https://github.com/org/my-game.git",
        }

    Returns:
        {
            "success": bool,
            "pack_name": str,
            "scope": "project" | "user",
            "install_root": str,
            "installed_targets": ["claude", "codebuddy", "cursor", "workbuddy"],
            "copied_files": [...],
            "skipped": [...],
            "errors": [...],
        }
    """
    if scope not in ("project", "user"):
        return {"success": False, "errors": [f"未知安装范围 scope={scope!r}，允许 project / user"]}
    if scope == "project" and not project_path:
        return {"success": False, "errors": ["项目级安装缺少 project_path"]}
    # 白名单校验（防御纵深）：即便绕过 API 直接调用本函数，也拒绝路径穿越。
    if not is_valid_pack_name(pack_name):
        return {"success": False, "errors": [f"非法 Pack 名称: {pack_name!r}"]}

    ctx = project_ctx or {}
    pack_dir = _PACKS_DIR / pack_name

    if not pack_dir.exists():
        return {"success": False, "errors": [f"Pack '{pack_name}' 不存在"]}

    meta_file = pack_dir / "pack.json"
    if not meta_file.exists():
        return {"success": False, "errors": [f"Pack '{pack_name}' 缺少 pack.json"]}

    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"success": False, "errors": [f"pack.json 解析失败: {e}"]}
    if not isinstance(meta, dict):
        return {"success": False, "errors": ["pack.json 应为 JSON 对象"]}

    declared_targets = meta.get("targets", list(ALL_CLI_TARGETS))
    # 用户级安装的目的是「一次装好、任意 CLI 后端都能用」，因此强制覆盖全部 4 个 CLI，
    # 不受某个 Pack 自身声明不足（如旧 pack.json 只写了 claude/codebuddy）的限制。
    if scope == "user":
        declared_targets = list(ALL_CLI_TARGETS)
    targets = _detect_cli_targets(project_path, declared_targets)
    install_root = str(Path.home()) if scope == "user" else str(Path(project_path))

    installed_targets: List[str] = []
    skipped: List[str] = []
    files = _PackFiles(pack_name, meta.get("description", pack_name), scope, ctx)

    base_root = Path(install_root)

    # 1. 安装 shared/（安装到所有目标 CLI）
    shared_dir = pack_dir / "shared"
    if shared_dir.exists():
        for target in targets:
            dst_root = base_root / f".{target}"
            if files.install(shared_dir, dst_root, target, shared=True) and target not in installed_targets:
                installed_targets.append(target)

    # 2. 安装 CLI 特有目录（claude/ codebuddy/ cursor/ workbuddy/）
    for target in targets:
        src_dir = pack_dir / target
        if not src_dir.exists():
            if not shared_dir.exists():
                skipped.append(f"{target}: Pack 未提供该 CLI 的配置")
            continue
        dst_root = base_root / f".{target}"
        if files.install(src_dir, dst_root, target) and target not in installed_targets:
            installed_targets.append(target)

    success = len(installed_targets) > 0
    if files.errors:
        logger.warning("pack install %s partial errors: %s", pack_name, files.errors)
    if success:
        logger.info("pack '%s' -> %s  scope=%s targets=%s", pack_name, install_root, scope, installed_targets)

    return {
        "success": success,
        "pack_name": pack_name,
        "scope": scope,
        "install_root": install_root,
        "installed_targets": installed_targets,
        "copied_files": files.copied,
        "skipped": skipped,
        "errors": files.errors,
    }


def install_packs(
    pack_names: List[str],
    project_path: str = "",
    project_ctx: Optional[Dict[str, str]] = None,
    scope: str = "project",
) -> List[Dict[str, Any]]:
    """批量安装多个 Pack，返回每个 Pack 的安装结果列表。"""
    return [install_pack(name, project_path, project_ctx, scope) for name in pack_names]


class PackManager:
    """为 API 提供固定的操作面；每次使用宿主当前的目录和安装实现。"""
    @property
    def root(self):
        return _PACKS_DIR

    def list(self):
        return list_packs()

    def score(self, meta, traits):
        return score_pack(meta, traits)

    def valid_name(self, name):
        return is_valid_pack_name(name)

    def install(self, name, project_path, project_ctx, scope="project"):
        return install_pack(name, project_path, project_ctx, scope=scope)


manager = PackManager()
