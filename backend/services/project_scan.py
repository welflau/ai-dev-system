"""导入目录时读取工作区信息。磁盘探测放在线程中，Git 和 P4 沿用各自的异步客户端。"""
import asyncio
import json
import logging
import os
from pathlib import Path

from p4_manager import p4_manager
from project_detection import detect_traits
import vcs_detector

logger = logging.getLogger("api.projects")
_SOURCE_EXTENSIONS = {".py", ".js", ".ts", ".cpp", ".cs"}
_GENERATED_DIRS = {".git", ".venv", "__pycache__", "node_modules"}
_ENGINES = tuple(map(Path, ("C:/Program Files/Epic Games", "D:/Program Files/Epic Games", "E:/UE", "D:/UE", "F:/UE")))


def _has_code(root):
    for _, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if name not in _GENERATED_DIRS]
        if any(os.path.splitext(name)[1].lower() in _SOURCE_EXTENSIONS for name in files):
            return True
    return False


def _project_name(root):
    name = root.name.replace("-", " ").replace("_", " ")
    try:
        package = json.loads((root / "package.json").read_text(encoding="utf-8", errors="ignore"))
        if isinstance(package, dict) and isinstance(package.get("name"), str) and package["name"]:
            name = package["name"].replace("-", " ").replace("_", " ").title()
    except (OSError, ValueError):
        pass
    ue = next(root.glob("*.uproject"), None)
    return (ue.stem if ue else name), ue


def _engine_info(uproject, extra_paths):
    try:
        meta = json.loads(uproject.read_text(encoding="utf-8", errors="ignore"))
        assoc = meta.get("EngineAssociation", "") if isinstance(meta, dict) else ""
        if isinstance(assoc, str) and assoc.strip():
            for root in _ENGINES:
                if not root.is_dir():
                    continue
                for child in root.iterdir():
                    if child.is_dir() and assoc.lower() in child.name.lower():
                        extra_paths.append({"path": str(child), "vcs": "git", "auto_detected": True,
                                            "writable": False, "label": f"UE 引擎 ({assoc})"})
                        return {"engine_path": str(child), "engine_type": "UE5" if "5" in assoc else "UE4"}
        return {"engine_path_warning": f"未找到 UE 引擎路径（EngineAssociation={assoc}），请手动配置"}
    except (OSError, ValueError) as exc:
        logger.debug("读取引擎位置失败: %s", exc)
        return {}


async def git_remotes(git, local_path):
    rc, out, _ = await git._run_git(local_path, "remote", "-v")
    if rc or not out:
        return []
    seen = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            seen[parts[0]] = parts[1]
    return [{"name": name, "url": url} for name, url in seen.items()]


async def _vcs_info(path, git):
    vcs = await vcs_detector.detect_vcs(path)
    data = {"root_vcs": vcs.value}
    if vcs == vcs_detector.VCSType.GIT:
        data["git_repo_path"] = path
        remotes = await git_remotes(git, path)
        if remotes:
            data.update(git_remotes=remotes, git_remote_url=remotes[0]["url"])
    elif vcs == vcs_detector.VCSType.P4:
        data["p4_root"] = path
        info = await p4_manager.p4_info(cwd=path)
        if info:
            data["p4_info"] = {"client": info.get("Client name"), "server": info.get("Server address"),
                               "root": info.get("Client root")}
    return data


def visible_traits(data):
    return [{k: c[k] for k in ("trait", "confidence", "evidence")} for c in data["candidates"]]


async def inspect_directory(path, git):
    root = Path(path)
    result = {"already_exists": False, "path": path, **await _vcs_info(path, git)}
    name, ue = await asyncio.to_thread(_project_name, root)
    extra_paths = await vcs_detector.scan_project_paths(path)
    result.update(project_name=name, extra_paths=extra_paths)
    if ue:
        result.update(await asyncio.to_thread(_engine_info, ue, extra_paths))
    try:
        detection = await asyncio.to_thread(detect_traits, root)
        candidates = visible_traits(detection)
        traits = [c["trait"] for c in candidates if c["confidence"] >= 0.7]
        result.update(detected_traits=candidates, trait_warnings=detection.get("warnings") or [], traits=traits,
                      suggested_preset=detection.get("suggested_preset"), tech_stack=infer_tech_stack(traits))
    except Exception as exc:
        result.update(traits=[], detected_traits=[], traits_warning=str(exc))
    result["suggested_mode"] = "manual" if await asyncio.to_thread(_has_code, root) else "auto"
    return result


def infer_tech_stack(traits):
    labels = {"engine:ue5":"Unreal Engine 5", "engine:unity":"Unity", "engine:godot":"Godot",
              "lang:cpp":"C++", "lang:python":"Python", "lang:javascript":"JavaScript", "lang:typescript":"TypeScript",
              "lang:csharp":"C#", "lang:rust":"Rust", "framework:react":"React", "framework:fastapi":"FastAPI",
              "framework:django":"Django", "framework:phaser":"Phaser"}
    return ", ".join(labels[t] for t in traits if t in labels)


def _git_project_files(root):
    result = {}
    for filename in ("README.md", "README.txt", "readme.md", "readme.txt"):
        readme = root / filename
        if readme.exists():
            try:
                with readme.open(encoding="utf-8", errors="ignore") as stream:
                    from itertools import islice
                    lines = [line.strip() for line in islice(stream, 100)]
                excerpt = [line for line in lines if line and not line.startswith("#")][:10]
                if excerpt:
                    result["description"] = "\n".join(excerpt) + "..."
            except OSError as exc:
                logger.warning("读取 README 失败: %s", exc)
            break
    markers = {"Python": ("requirements.txt", "pyproject.toml", "setup.py"), "Node.js": ("package.json",),
               "Java": ("pom.xml", "build.gradle"), "Go": ("go.mod",), "Rust": ("Cargo.toml",)}
    stack = [label for label, files in markers.items() if any((root / file).exists() for file in files)]
    if stack:
        result["tech_stack"] = ", ".join(stack)
    return result


async def describe_local_project(local_path, git, detect):
    result = {}

    # 提取项目名称（从路径最后一级目录）
    result["project_name"] = os.path.basename(local_path).replace("-", " ").replace("_", " ").title()

    # 检查是否是 Git 仓库
    git_dir = os.path.join(local_path, ".git")
    is_git_repo = os.path.isdir(git_dir)
    result["is_git_repo"] = is_git_repo

    if is_git_repo:
        # 读取所有 remote（去重 fetch/push 同名条目）
        remotes = await git_remotes(git, local_path)
        if remotes:
            result["git_remotes"] = remotes
            result["git_remote_url"] = remotes[0]["url"]
        result.update(await asyncio.to_thread(_git_project_files, Path(local_path)))
    # v0.17 Phase D：用 ProjectTypeDetectorAction 探测 traits
    try:
        d = await asyncio.to_thread(detect, Path(local_path))
        result["detected_traits"] = visible_traits(d)
        result["suggested_preset"] = d.get("suggested_preset")
        result["preset_match_score"] = d.get("preset_match_score", 0)
        result["trait_warnings"] = d.get("warnings") or []
    except Exception as e:
        logger.warning("trait 探测失败（忽略）: %s", e)

    return result
