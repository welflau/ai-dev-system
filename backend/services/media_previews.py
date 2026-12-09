"""将历史产物、仓库截图和阶段日志合成时间轴预览，不修改持久化数据。"""
from ticket_stages import stage_is_ready
from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import re
from urllib.parse import urlsplit

from git_manager import git_manager
from project_traits import is_video_traits, parse_traits
from repositories import artifacts, environments, projects, tickets

log = logging.getLogger(__name__)
IMAGE = re.compile(r"\.(png|jpg|jpeg|gif|svg|webp|bmp)$", re.I)
QUOTED_IMAGE = re.compile(r"`([^`]+\.(?:png|jpg|jpeg|gif|svg|webp))`", re.I)
REPORTS = ("dev-notes.md", "code-review.md", "acceptance-review.md", "PRD.md", "architecture.md")
BUILTIN_PATH = re.compile(r"^/api/projects/[^/]+/preview/(?:dev|test|prod)(?:/|$)")


def bind_preview_links(items, origin):
    """旧版工作台的网页标签只接受绝对地址；只绑定用于跳转的字段，保留原始日志。"""
    for item in items:
        raw = item.get("_preview_url") or (item.get("_detail") or {}).get("preview_url")
        if not isinstance(raw, str):
            continue
        try:
            url = urlsplit(raw)
            if not BUILTIN_PATH.match(url.path):
                continue
            if url.netloc or url.scheme:
                if (url.scheme not in ("http", "https") or url.username is not None or
                        url.hostname not in ("localhost", "127.0.0.1", "::1")):
                    continue
            item["_preview_url"] = origin + url._replace(scheme="", netloc="").geturl()
        except ValueError:
            continue


def extend_unique(items, values):
    for value in values:
        if value and value not in items:
            items.append(value)


@dataclass
class Sources:
    assets: list = field(default_factory=list)
    artifacts: list = field(default_factory=list)
    dev: list = field(default_factory=list)
    play: list = field(default_factory=list)
    acceptance: list = field(default_factory=list)
    reports: dict = field(default_factory=dict)
    root: str = ""
    url: str = ""

    def relative(self, path):
        value = str(path or "").strip().replace("\\", "/")
        return value[len(self.root):] if self.root and value.lower().startswith(self.root.lower()) else value


def manifest_paths(content):
    raw = str(content)
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            raw = "\n".join(str(v) for v in (obj.get("files") or {}).values()) + "\n" + raw
    except (ValueError, AttributeError, TypeError):
        pass
    for path in re.findall(r"""path:\s*([^\s\r\n"'\\}]+)""", raw):
        if IMAGE.search(path):
            yield path.strip().replace("\\", "/")


async def read_artifacts(store, ticket_id, src):
    for row in await artifacts.media_for_ticket(store, ticket_id) or []:
        if row.get("type") == "asset_manifest" and row.get("content") and not src.assets:
            extend_unique(src.assets, manifest_paths(row["content"]))
        elif row.get("type") == "screenshot" and row.get("path"):
            extend_unique(src.artifacts, [str(row["path"]).strip().replace("\\", "/")])


def collect_result(raw, src):
    if not raw:
        return
    try:
        result = json.loads(raw)
        if not isinstance(result, dict):
            return
        step = result.get("self_test")
        if isinstance(step, dict):
            for shot in step.get("screenshots") or []:
                url = shot.get("url") if isinstance(shot, dict) else str(shot or "")
                extend_unique(src.dev, [url.replace("\\", "/")])
        if result.get("screenshot_path"):
            src.acceptance.append(str(result["screenshot_path"]).replace("\\", "/"))
    except (ValueError, TypeError, AttributeError):
        log.debug("无法解析时间轴截图结果", exc_info=True)


def collect_disk(root, req_id, ticket_id, src):
    rel = Path("docs", "Reqs", str(req_id).split("-")[-1], str(ticket_id).split("-")[-1])
    folder = Path(root) / rel
    if not folder.is_dir() or not folder.resolve().is_relative_to(Path(root).resolve()):
        return
    src.reports.update({name: (rel / name).as_posix() for name in REPORTS if (folder / name).is_file()})
    for png in sorted((folder / "screenshots").glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True):
        path = (rel / "screenshots" / png.name).as_posix()
        if png.name.startswith("dev_"):
            extend_unique(src.dev, [path])
        elif png.name == "h5_playtest.png":
            extend_unique(src.play, [path])
        elif png.name.startswith("acceptance_"):
            extend_unique(src.acceptance, [path])


def preview_url(rows):
    for running_only in (True, False):
        for env in ("dev", "test", "prod"):
            row = rows.get(env) or {}
            if row.get("url") and (not running_only or row.get("status") == "running"):
                return str(row["url"])
    return ""


async def read_ticket(store, ticket_id, src):
    row = await tickets.media_context(store, ticket_id) or {}
    project = row.get("project_id")
    root = None
    if project:
        settings = await projects.repo_and_traits(store, project) or {}
        root = settings.get("git_repo_path") or git_manager._repo_path(project)
        if root:
            src.root = str(root).replace("\\", "/").rstrip("/") + "/"
        traits = parse_traits(settings.get("traits"))
        if not is_video_traits(traits) and not {"pipeline:content", "category:content"}.intersection(traits):
            src.url = preview_url(await environments.for_project(store, project))
    collect_result(row.get("result"), src)
    if root and row.get("requirement_id") and ticket_id:
        collect_disk(root, row["requirement_id"], ticket_id, src)


def attach(item, src, media, paths=(), *, url="", report=""):
    extend_unique(media, map(src.relative, paths))
    if url:
        item["_preview_url"] = str(url)
    if report in src.reports:
        item["_report_files"] = [src.reports[report]]


def annotate_comment(item, src):
    phase, content = str(item.get("phase") or ""), str(item.get("content") or "")
    media = []
    if phase == "assets_ready" or "资产落地完成" in content:
        attach(item, src, media, src.assets)
    elif phase == "development_done" or "自测：" in content:
        attach(item, src, media, src.dev[:1], url=src.url, report="dev-notes.md")
    attach(item, src, media, QUOTED_IMAGE.findall(content))
    if media:
        item["_media_paths"] = media
    if stage_is_ready(phase):
        paths = map(src.relative, re.findall(r"`([^`]+)`", content))
        reports = [p for p in paths if "/" in p and not p.endswith(".ads-waiting-human.json")]
        if reports:
            item["_report_files"] = reports


@dataclass
class LogEntry:
    agent: str
    action: str
    status: str
    msg: str
    step: str
    url: str


# 各规则可叠加；按旧时间轴优先级补图、报告和预览链接。
RULES = (
    (lambda e: e.agent == "ArtistAgent" and e.action in ("generate_assets", "thought_done", "complete"),
     lambda s, e: (s.assets, "", "")),
    (lambda e: (e.action == "skill_step_done" and e.step == "自测验证") or
               (e.action == "complete" and e.agent == "DevAgent" and ("自测" in e.msg or e.status == "development_done")),
     lambda s, e: (s.dev[:1], s.url, "dev-notes.md")),
    (lambda e: (e.action in ("skill_step_done", "skill_step_error") and "H5 试玩" in e.step) or
               (e.agent == "TestAgent" and e.action in ("complete", "reject") and
                (e.status in ("h5_playtest_passed", "h5_playtest_failed") or "H5 试玩" in e.msg)),
     lambda s, e: (s.play, e.url or s.url, "")),
    (lambda e: e.agent == "ReviewAgent" and e.action == "code_review",
     lambda s, e: ((), "", "code-review.md")),
    (lambda e: e.agent == "ProductAgent" and e.action in ("thought_done", "accept", "reject"),
     lambda s, e: (s.acceptance[:1], s.url, "acceptance-review.md")),
    (lambda e: e.agent == "TestAgent" and e.action == "complete" and ("测试通过" in e.msg or e.status == "testing_done"),
     lambda s, e: (s.artifacts or s.play or s.dev[:1], s.url, "")),
    (lambda e: e.agent == "DeployAgent" and e.action == "complete",
     lambda s, e: ((), e.url or s.url, "")),
)


def detail_paths(detail, keys, object_key, src):
    for key in keys:
        if isinstance(detail.get(key), list):
            for entry in detail[key]:
                yield src.relative(entry.get(object_key) if isinstance(entry, dict) else entry)


def annotate_log(item, src):
    detail = item.get("_detail") or {}
    entry = LogEntry(str(item.get("agent_type") or ""), str(item.get("action") or ""),
                     str(item.get("to_status") or ""), str(item.get("_message") or detail.get("message") or ""),
                     str(detail.get("step_name") or ""), detail.get("preview_url") or "")
    media = []
    explicit = detail_paths(detail, ("media_paths", "screenshots", "file_paths", "git_files", "files"), "url", src)
    extend_unique(media, (p for p in explicit if "/" in p and IMAGE.search(p)))
    for matches, preview in RULES:
        if matches(entry):
            paths, url, report = preview(src, entry)
            attach(item, src, media, paths, url=url, report=report)
    if media:
        item["_media_paths"] = media[:12]
    if detail.get("skill_status") == "waiting_human" or stage_is_ready(entry.status):
        files = list(item.get("_report_files") or [])
        extras = list(filter(None, detail_paths(detail, ("file_paths", "files", "outputs"), "path", src)))
        if extras:
            extend_unique(files, extras)
            item["_report_files"] = files


async def annotate_media_previews(store, ticket_id, items):
    src = Sources()
    for collect in (read_artifacts, read_ticket):
        try:
            await collect(store, ticket_id, src)
        except Exception:
            log.debug("工单 %s 的媒体来源 %s 不可用", ticket_id, collect.__name__, exc_info=True)
    for item in items:
        (annotate_comment if item.get("_type") == "comment" else annotate_log)(item, src)
    return items
