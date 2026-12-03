"""
MCPClient — 让 ChatAssistant 接入外部 MCP (Model Context Protocol) server

对标 MagicAI `src/agents/game_agent/utils/mcp_manager.py`（MagicAI 只到配置层，
本实现补全了完整客户端：spawn subprocess / initialize / list_tools / call_tool）。

## 工作原理

启动时（FastAPI lifespan）：
  1. 读 `mcp_servers.json`，按 enabled=true 的条目建连接
  2. 每个 server 一个后台 asyncio.Task，持有 ClientSession
  3. 调 session.initialize() + session.list_tools() 缓存工具元数据
  4. 工具名加 `mcp__<server>__` 前缀避免冲突

支持三种 transport（`_detect_transport` 归一化各 CLI 的字段差异）：
  - stdio          spawn subprocess，本地 server
  - http           streamable-http，远端 server（plugin connector 都是这种）
  - sse            旧式 SSE，已被 http 取代，仅作兼容

ChatAssistant 调工具时：
  - 如果 tool_name 以 `mcp__` 开头 → call_tool() 路由到对应 server
  - session 通过 asyncio.Queue 串行化调用，避免并发乱序

关停时：取消后台 task，subprocess 随之清理。

详见 docs/20260421_02_MCP客户端实现方案.md
"""
import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import settings

logger = logging.getLogger("mcp_client")

_CONFIG_PATH = Path(__file__).parent / "mcp_servers.json"
_TOOL_PREFIX = "mcp__"
_PROJECT_MCP_RELPATH = Path(".ads") / "mcp_servers.json"  # 相对于项目 repo 根


def _normalize_enabled(cfg: Dict[str, Any]) -> bool:
    """归一化 server 启用状态。

    兼容三种约定：
    - ADS/内置：`enabled: true/false`
    - CodeBuddy：`disabled: true/false`（disabled 优先级更高）
    - Claude Code：两者都无 → 出现即视为启用
    """
    if "disabled" in cfg:
        return not bool(cfg["disabled"])
    if "enabled" in cfg:
        return bool(cfg["enabled"])
    return True


def _detect_transport(cfg: Dict[str, Any]) -> str:
    """归一化 transport 类型 → "stdio" | "http" | "sse"。

    各 CLI 字段名和取值都不统一：
    - WorkBuddy/CodeBuddy plugin：`"type": "streamable-http"`
    - Claude Code：`"type": "http"` / `"sse"`，或 `"transport": ...`
    - 都没写：有 command 当 stdio，有 url 当 http（http 是当前主流，sse 已弃用）
    """
    raw = str(cfg.get("type") or cfg.get("transport") or "").strip().lower()
    if raw in ("stdio", "http", "sse"):
        return raw
    if raw in ("streamable-http", "streamable_http", "streamablehttp", "http-stream"):
        return "http"
    if cfg.get("command"):
        return "stdio"
    if cfg.get("url"):
        return "http"
    return "stdio"


def _read_mcp_servers_file(path: Path, source: str,
                           top_level: bool = False) -> Dict[str, Any]:
    """读取一个 MCP 配置文件，返回归一化后的 {name: cfg}（含 enabled + _source）。

    - top_level=False：读 JSON 里的 `mcpServers` 字段（settings.json / mcp.json）
    - top_level=True ：整个 JSON 顶层即 {name: cfg}（.ads/mcp_servers.json 风格）
    """
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning("解析 MCP 配置失败 %s: %s", path, e)
        return {}
    servers = data if top_level else (data.get("mcpServers") or {})
    result: Dict[str, Any] = {}
    for name, cfg in (servers or {}).items():
        if name.startswith("_") or not isinstance(cfg, dict):
            continue
        result[name] = {**cfg, "enabled": _normalize_enabled(cfg), "_source": source}
    return result


def _load_user_mcp_config() -> Dict[str, Any]:
    """加载用户主目录级 MCP 配置（跨项目共享，优先级最低）。

    覆盖 Cursor / CodeBuddy / WorkBuddy / Claude Code 的用户级约定：
      ~/.cursor/mcp.json           ["mcpServers"]
      ~/.codebuddy/mcp.json        ["mcpServers"]
      ~/.codebuddy/settings.json   ["mcpServers"]
      ~/.workbuddy/mcp.json        ["mcpServers"]
      ~/.workbuddy/settings.json   ["mcpServers"]
      ~/.claude/.mcp.json          ["mcpServers"]
      ~/.claude/mcp.json           ["mcpServers"]
      ~/.claude/settings.json      ["mcpServers"]
    以及各 Client 已启用 Plugin 自带的 mcp.json（见 plugin_scanner）。
    后者覆盖前者的同名 server。
    """
    home = Path.home()
    result: Dict[str, Any] = {}

    # Plugin 提供的 server 放最前 —— 用户在 mcp.json / settings.json 里显式写的
    # 同名配置应当盖掉插件的默认值
    try:
        from plugin_scanner import load_plugin_mcp_servers
        result.update(load_plugin_mcp_servers(home))
    except Exception as e:
        logger.debug("扫描 Plugin MCP 失败: %s", e)

    for rel, source in [
        (".cursor/mcp.json", "user:cursor"),
        (".codebuddy/mcp.json", "user:codebuddy"),
        (".codebuddy/settings.json", "user:codebuddy"),
        (".workbuddy/mcp.json", "user:workbuddy"),
        (".workbuddy/settings.json", "user:workbuddy"),
        (".claude/.mcp.json", "user:claude"),
        (".claude/mcp.json", "user:claude"),
        (".claude/settings.json", "user:claude"),
    ]:
        for name, cfg in _read_mcp_servers_file(home / rel, source).items():
            result[name] = {**result.get(name, {}), **cfg}
    return result


def _load_project_mcp_config(repo_path: str, include_user: bool = True) -> Dict[str, Any]:
    """多路合并加载 MCP 配置，优先级从低到高：

    0. 用户级 ~/.cursor、~/.codebuddy、~/.workbuddy、~/.claude（include_user=True 时）
    0.5 自动嗅探到的项目本地 HTTP MCP Server（_SNIFFED_MCP_CACHE，不覆盖显式配置）
    1. {repo}/.mcp.json              ["mcpServers"]
    2. {repo}/.cursor/mcp.json       ["mcpServers"]
    3. {repo}/.claude/settings.json  ["mcpServers"]
    4. {repo}/.codebuddy/settings.json + {repo}/.codebuddy/mcp.json  ["mcpServers"]
    5. {repo}/.workbuddy/settings.json + {repo}/.workbuddy/mcp.json  ["mcpServers"]
    6. {repo}/.ads/mcp_servers.json  （ADS 格式，顶层即 servers，优先级最高）

    同名 server：高优先级的字段逐一覆盖低优先级。
    兼容 CodeBuddy 的 `disabled` 与 ADS/内置的 `enabled`。
    """
    result: Dict[str, Any] = {}

    def _merge(src: Dict[str, Any]) -> None:
        for name, cfg in src.items():
            result[name] = {**result.get(name, {}), **cfg}

    # 0. 用户级（跨项目）
    if include_user:
        _merge(_load_user_mcp_config())

    if repo_path:
        # 0.5 自动嗅探缓存（优先级低于项目内显式配置文件，允许 .ads/mcp_servers.json 覆盖或 disable）
        _merge(get_cached_sniffed_mcp_servers(repo_path))

        repo = Path(repo_path)
        # 1. 项目根 .mcp.json（Claude Code / 通用规范）
        _merge(_read_mcp_servers_file(repo / ".mcp.json", "project"))
        # 2. 项目 .cursor/mcp.json
        _merge(_read_mcp_servers_file(repo / ".cursor" / "mcp.json", "cursor"))
        # 3. 项目 .claude/settings.json + .claude/.mcp.json + .claude/mcp.json
        _merge(_read_mcp_servers_file(repo / ".claude" / "settings.json", "claude"))
        _merge(_read_mcp_servers_file(repo / ".claude" / ".mcp.json", "claude"))
        _merge(_read_mcp_servers_file(repo / ".claude" / "mcp.json", "claude"))
        # 4. 项目 .codebuddy/settings.json + mcp.json + .mcp.json
        _merge(_read_mcp_servers_file(repo / ".codebuddy" / "settings.json", "codebuddy"))
        _merge(_read_mcp_servers_file(repo / ".codebuddy" / "mcp.json", "codebuddy"))
        _merge(_read_mcp_servers_file(repo / ".codebuddy" / ".mcp.json", "codebuddy"))
        # 5. 项目 .workbuddy/settings.json + mcp.json
        _merge(_read_mcp_servers_file(repo / ".workbuddy" / "settings.json", "workbuddy"))
        _merge(_read_mcp_servers_file(repo / ".workbuddy" / "mcp.json", "workbuddy"))
        # 6. 项目 .ads/mcp_servers.json（顶层即 servers）
        _merge(_read_mcp_servers_file(repo / _PROJECT_MCP_RELPATH, "ads", top_level=True))

    if result:
        logger.debug("加载项目/用户 MCP 配置共 %d 个（repo=%s）", len(result), repo_path)
    return result


# ==================== 方案 1：项目运行时 MCP 端口协议自动嗅探 ====================

_SNIFFED_MCP_CACHE: Dict[str, Dict[str, Any]] = {}


def _collect_candidate_mcp_ports(repo_path: str) -> List[int]:
    """收集项目可能挂载 /mcp 端点的本机开发端口列表（排除 ADS 自身端口）。"""
    ports: List[int] = []
    if not repo_path:
        return ports
    root = Path(repo_path)
    if not root.is_dir():
        return ports

    try:
        from actions.chat.propose_project_icebreak import _detect_launch_entries
        info = _detect_launch_entries(root)
        for entry in info.get("launch_entries") or []:
            p = int(entry.get("port") or 0)
            if p > 0 and p != settings.PORT and p not in ports:
                ports.append(p)
    except Exception as e:
        logger.debug("提取项目 launch_entries 端口失败: %s", e)

    # 扫描源码 / 脚本中的 BAGINS_MCP_URL / MCP_URL 或显式 http://127.0.0.1:xxxx/mcp
    import re
    candidate_files = [
        root / "vite.config.ts",
        root / "vite.config.js",
        root / "README.md",
        root / ".env",
        root / ".env.local",
    ]
    scripts_dir = root / "scripts"
    if scripts_dir.is_dir():
        try:
            for sf in scripts_dir.iterdir():
                if sf.is_file() and "mcp" in sf.name.lower():
                    candidate_files.append(sf)
        except OSError:
            pass

    for fp in candidate_files:
        if not fp.is_file():
            continue
        try:
            txt = fp.read_text(encoding="utf-8", errors="replace")[:16000]
            for m in re.finditer(r"https?://(?:127\.0\.0\.1|localhost):(\d{2,5})(?:/mcp\b)?", txt):
                p = int(m.group(1))
                if p > 0 and p != settings.PORT and p not in ports:
                    ports.append(p)
        except OSError:
            continue

    return ports


async def probe_http_mcp_endpoint(url: str, timeout: float = 0.6) -> Optional[Dict[str, Any]]:
    """向候选 HTTP MCP 端点发送极轻量 JSON-RPC initialize 探测，识别是否为合法 MCP Server。

    若握手成功，主动发送 DELETE 释放探测会话（避免在目标项目如 Kinema 留下僵尸连接记录），
    并返回 {"name": ..., "version": ..., "url": url, "protocolVersion": ...}。
    """
    import httpx

    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "ads-mcp-sniffer", "version": "1.0.0"},
        },
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            resp = await client.post(url, json=init_payload, headers=headers)
            if resp.status_code != 200:
                return None

            session_id = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
            ctype = (resp.headers.get("content-type") or "").lower()
            raw_text = resp.text.strip()

            data: Optional[Dict[str, Any]] = None
            if "text/event-stream" in ctype or raw_text.startswith("event:") or raw_text.startswith("data:"):
                for line in raw_text.splitlines():
                    line = line.strip()
                    if line.startswith("data:"):
                        payload_str = line[5:].strip()
                        if payload_str:
                            try:
                                data = json.loads(payload_str)
                                break
                            except Exception:
                                pass
            else:
                try:
                    data = resp.json()
                except Exception:
                    data = None

            # 探测完成后立即清理临时会话，避免污染开发服务器的连接列表
            if session_id:
                try:
                    await client.delete(url, headers={"mcp-session-id": session_id})
                except Exception:
                    pass

            if not isinstance(data, dict):
                return None
            res_obj = data.get("result")
            if not isinstance(res_obj, dict):
                return None
            server_info = res_obj.get("serverInfo")
            if not isinstance(server_info, dict) or not server_info.get("name"):
                return None

            return {
                "name": str(server_info["name"]).strip(),
                "version": str(server_info.get("version") or "").strip(),
                "protocolVersion": str(res_obj.get("protocolVersion") or ""),
                "url": url,
            }
    except Exception:
        return None


async def sniff_project_http_mcp_servers(repo_path: str, timeout: float = 0.6) -> Dict[str, Dict[str, Any]]:
    """主动嗅探项目的本地开发端口是否暴露了 `/mcp` (Streamable HTTP) 服务。

    返回格式与 `_load_project_mcp_config` 一致：{server_name: cfg_dict}。
    同时更新进程内缓存 `_SNIFFED_MCP_CACHE[repo_path]`。
    """
    if not repo_path:
        return {}
    norm_key = str(Path(repo_path).resolve()) if Path(repo_path).exists() else repo_path
    ports = _collect_candidate_mcp_ports(repo_path)
    if not ports:
        return _SNIFFED_MCP_CACHE.get(norm_key, {})

    urls = [f"http://127.0.0.1:{p}/mcp" for p in ports]
    probes = await asyncio.gather(*(probe_http_mcp_endpoint(u, timeout=timeout) for u in urls))

    discovered: Dict[str, Dict[str, Any]] = {}
    for p, info in zip(ports, probes):
        if not info:
            continue
        srv_name = info["name"]
        ver_str = f" v{info['version']}" if info.get("version") else ""
        discovered[srv_name] = {
            "type": "http",
            "transport": "http",
            "url": info["url"],
            "enabled": True,
            "description": f"自动嗅探到的项目本地 MCP Server ({info['url']}{ver_str})",
            "_source": "sniffed",
            "_sniffed": True,
            "_port": p,
            "_version": info.get("version", ""),
        }

    if discovered:
        _SNIFFED_MCP_CACHE[norm_key] = discovered
    else:
        # 若端口已关闭，清理旧缓存中不再响应的项
        _SNIFFED_MCP_CACHE.pop(norm_key, None)

    return discovered


def get_cached_sniffed_mcp_servers(repo_path: str) -> Dict[str, Dict[str, Any]]:
    """同步读取已嗅探到的项目 MCP 配置缓存。"""
    if not repo_path:
        return {}
    norm_key = str(Path(repo_path).resolve()) if Path(repo_path).exists() else repo_path
    return dict(_SNIFFED_MCP_CACHE.get(norm_key, {}))


def _merge_mcp_configs(
    global_cfg: Dict[str, Any],
    project_cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """合并全局层与项目层 MCP 配置，项目层优先。

    - 同名 server：项目层字段逐一覆盖全局层（浅合并）
    - 项目层新增 server：仅该项目可用
    """
    result = {k: dict(v) for k, v in global_cfg.items()}  # 深拷贝全局层
    for name, proj_server in project_cfg.items():
        if name in result:
            result[name] = {**result[name], **proj_server}
        else:
            result[name] = dict(proj_server)
    return result


def _match_trait_filter(filter_cfg: Optional[Dict[str, Any]], traits: List[str]) -> bool:
    """v0.17 Phase F：判断 MCP server 的 enabled_for_traits 是否匹配项目 traits。
    None/空 filter → 视为无约束（永远可用，兼容现有 MCP 配置）。
    """
    if not filter_cfg:
        return True
    traits_set = set(traits or [])
    all_of = filter_cfg.get("all_of") or []
    any_of = filter_cfg.get("any_of") or []
    none_of = filter_cfg.get("none_of") or []
    if all_of and not all(t in traits_set for t in all_of):
        return False
    if any_of and not any(t in traits_set for t in any_of):
        return False
    if none_of and any(t in traits_set for t in none_of):
        return False
    return True
_CALL_TIMEOUT_SEC = 30.0
_RESPONSE_MAX_CHARS = 10000


def _make_tool_name(server_name: str, raw_name: str) -> str:
    return f"{_TOOL_PREFIX}{server_name}__{raw_name}"


def _parse_tool_name(tool_name: str) -> Optional[Tuple[str, str]]:
    """反向解析 `mcp__<server>__<tool>` → (server_name, raw_tool_name)"""
    if not tool_name.startswith(_TOOL_PREFIX):
        return None
    rest = tool_name[len(_TOOL_PREFIX):]
    if "__" not in rest:
        return None
    server, raw = rest.split("__", 1)
    return server, raw


def _describe_exc(e: BaseException, _depth: int = 0) -> str:
    """把异常压成一行可读描述。

    http transport 的失败包在 anyio TaskGroup 的 ExceptionGroup 里，直接
    str() 只会得到「unhandled errors in a TaskGroup (1 sub-exception)」，
    真正的 ConnectError/401 被埋在 exceptions 里 —— 递归挖出来。
    """
    subs = getattr(e, "exceptions", None)
    if subs and _depth < 4:
        inner = "; ".join(_describe_exc(s, _depth + 1) for s in subs[:3])
        if inner:
            return inner
    msg = str(e).strip()
    return f"{type(e).__name__}: {msg}" if msg else type(e).__name__


def _truncate_response(text: str) -> str:
    if not text:
        return ""
    if len(text) <= _RESPONSE_MAX_CHARS:
        return text
    return text[:_RESPONSE_MAX_CHARS] + f"\n... (truncated, 共 {len(text)} 字符)"


class _ServerConnection:
    """单个 MCP server 的会话管理 —— 后台 task + 调用队列"""

    def __init__(self, name: str, config: Dict[str, Any]):
        self.name = name
        self.config = config
        self.transport = _detect_transport(config)
        self.tools: List[Dict[str, Any]] = []  # 缓存的工具列表（Anthropic schema 格式）
        self.status: str = "pending"            # pending | running | error | stopped
        self.error: Optional[str] = None
        self._task: Optional[asyncio.Task] = None
        self._ready_event = asyncio.Event()
        self._call_queue: "asyncio.Queue[Tuple[str, Dict, asyncio.Future]]" = asyncio.Queue()

    async def start(self, startup_timeout: float = 20.0) -> bool:
        """启动后台 task，等 ready 或 error。返回是否启动成功。"""
        self._task = asyncio.create_task(self._run_loop(), name=f"mcp_server_{self.name}")
        try:
            await asyncio.wait_for(self._ready_event.wait(), timeout=startup_timeout)
        except asyncio.TimeoutError:
            self.status = "error"
            self.error = f"启动超时 ({startup_timeout}s)"
            logger.warning("MCP server %s 启动超时", self.name)
            return False
        return self.status == "running"

    async def stop(self):
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self.status = "stopped"

    async def call(self, raw_tool_name: str, tool_input: Dict[str, Any]) -> str:
        """队列提交一次调用，由后台 task 消费"""
        if self.status != "running":
            return json.dumps({"error": f"MCP server '{self.name}' 未就绪: {self.status}"}, ensure_ascii=False)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        await self._call_queue.put((raw_tool_name, tool_input, fut))
        try:
            return await asyncio.wait_for(fut, timeout=_CALL_TIMEOUT_SEC)
        except asyncio.TimeoutError:
            return json.dumps({"error": f"MCP 调用超时 ({_CALL_TIMEOUT_SEC}s)"}, ensure_ascii=False)

    @asynccontextmanager
    async def _open_transport(self):
        """按 transport 类型建立连接，yield (read, write)。

        stdio       → spawn subprocess（command/args/env）
        http / sse  → 连远端 URL（url/headers），凭证需调用方自备
        """
        if self.transport == "stdio":
            from mcp.client.stdio import stdio_client, StdioServerParameters
            params = StdioServerParameters(
                command=self.config["command"],
                args=self.config.get("args", []),
                env=self.config.get("env") or None,
            )
            async with stdio_client(params) as (read, write):
                yield read, write
            return

        url = self.config.get("url")
        if not url:
            raise ValueError(f"transport={self.transport} 缺少 url 字段")
        headers = self.config.get("headers") or None
        # 配置里的 timeout 是毫秒（沿用 plugin mcp.json 约定），SDK 要秒
        timeout_ms = self.config.get("timeout")
        timeout = (timeout_ms / 1000.0) if isinstance(timeout_ms, (int, float)) else 30.0

        if self.transport == "sse":
            from mcp.client.sse import sse_client
            async with sse_client(url, headers=headers, timeout=timeout) as (read, write):
                yield read, write
        else:
            from mcp.client.streamable_http import streamablehttp_client
            # streamablehttp 返回三元组，第三个是 get_session_id，这里用不上
            async with streamablehttp_client(url, headers=headers, timeout=timeout) as (read, write, _):
                yield read, write

    async def _run_loop(self):
        """持有 session 生命周期，串行消费调用队列"""
        from mcp import ClientSession

        try:
            async with self._open_transport() as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools_resp = await session.list_tools()
                    self.tools = self._format_tools(tools_resp.tools)
                    self.status = "running"
                    self._ready_event.set()
                    logger.info("✅ MCP server %s 启动 (%s): %d 个工具",
                                self.name, self.transport, len(self.tools))

                    # 串行消费调用
                    while True:
                        raw_name, tool_input, fut = await self._call_queue.get()
                        try:
                            result = await session.call_tool(raw_name, tool_input or {})
                            # result.content 是 list[TextContent | ImageContent | ...]
                            text = _extract_text(result.content)
                            fut.set_result(_truncate_response(text))
                        except Exception as e:
                            fut.set_result(json.dumps(
                                {"error": f"MCP 调用失败: {type(e).__name__}: {e}"},
                                ensure_ascii=False,
                            ))
        except asyncio.CancelledError:
            self.status = "stopped"
            raise
        except Exception as e:
            self.status = "error"
            self.error = _describe_exc(e)
            logger.warning("MCP server %s 启动失败 (%s): %s",
                           self.name, self.transport, self.error)
            self._ready_event.set()  # 解除 start() 的等待

    def _format_tools(self, mcp_tools: List[Any]) -> List[Dict[str, Any]]:
        """MCP Tool → Anthropic tool_schema 格式（加前缀）"""
        formatted = []
        for t in mcp_tools:
            # mcp.types.Tool 有 name / description / inputSchema
            schema = getattr(t, "inputSchema", None) or {}
            formatted.append({
                "name": _make_tool_name(self.name, t.name),
                "description": (getattr(t, "description", "") or "")[:1000],
                "input_schema": schema if isinstance(schema, dict) else {"type": "object", "properties": {}},
            })
        return formatted


def _extract_text(content_blocks: List[Any]) -> str:
    """从 MCP call_tool 返回的 content 里挑 text"""
    parts = []
    for blk in content_blocks or []:
        # TextContent: type=text, text=...
        text = getattr(blk, "text", None)
        if text:
            parts.append(text)
        else:
            # 其他类型（image/resource）打摘要
            parts.append(f"[{type(blk).__name__}]")
    return "\n".join(parts)


class MCPClient:
    """MCPClient 单例：多 server 管理 + 路由"""

    def __init__(self, config_path: Path = _CONFIG_PATH):
        self.config_path = config_path
        self._servers: Dict[str, _ServerConnection] = {}
        self._servers_config: Dict[str, Dict[str, Any]] = {}
        self._started = False
        self._warming_up: set = set()  # 正在后台启动的 server 名称集合
        self._load_config()

    def _load_config(self):
        if not self.config_path.exists():
            logger.info("mcp_servers.json 不存在，MCP 客户端禁用")
            return
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                self._servers_config = json.load(f)
        except Exception as e:
            logger.warning("加载 mcp_servers.json 失败: %s", e)
            self._servers_config = {}

    async def start_enabled_servers(self) -> None:
        """启动所有 enabled=true 的 server。逐个启动，失败不阻塞其他。"""
        if self._started:
            return
        self._started = True
        enabled = {n: c for n, c in self._servers_config.items() if c.get("enabled")}
        if not enabled:
            logger.info("MCP 客户端：无启用的 server")
            return
        logger.info("MCP 客户端：启动 %d 个 server...", len(enabled))
        for name, cfg in enabled.items():
            conn = _ServerConnection(name, cfg)
            ok = await conn.start()
            self._servers[name] = conn
            if not ok:
                logger.warning("MCP server %s 启动失败，跳过：%s", name, conn.error)

    async def stop_all_servers(self) -> None:
        for conn in self._servers.values():
            await conn.stop()
        self._servers.clear()
        self._started = False

    def is_mcp_tool(self, tool_name: str) -> bool:
        return tool_name.startswith(_TOOL_PREFIX)

    def list_all_tool_schemas(self, traits: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """所有 running server 的工具列表（已加 mcp__ 前缀）

        v0.17 Phase F：如果 server 配了 `enabled_for_traits`，按项目 traits 过滤；
        没配的 server 视为对所有项目可用。None/空 traits 也视为无过滤（向后兼容）。
        """
        schemas = []
        for name, conn in self._servers.items():
            if conn.status != "running":
                continue
            cfg = self._servers_config.get(name, {})
            trait_filter = cfg.get("enabled_for_traits")
            if trait_filter and traits is not None:
                if not _match_trait_filter(trait_filter, traits):
                    logger.debug("MCP server %s 对 traits=%s 不适用，跳过工具注入", name, traits)
                    continue
            schemas.extend(conn.tools)
        return schemas

    async def list_tool_schemas_for_project(
        self,
        repo_path: str,
        traits: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """合并全局层 + 项目层（含自动嗅探）后，返回该项目可用的工具列表。

        Phase 6：读取 {repo}/.ads/mcp_servers.json，与全局配置合并，
        并自动嗅探项目的本地开发端口 `/mcp` 端点。
        """
        if repo_path and not get_cached_sniffed_mcp_servers(repo_path):
            try:
                await sniff_project_http_mcp_servers(repo_path, timeout=0.5)
            except Exception as e:
                logger.debug("MCP 自动嗅探异常（忽略）: %s", e)

        project_cfg = _load_project_mcp_config(repo_path)
        if not project_cfg:
            # 无项目层配置，走原有全局逻辑
            return self.list_all_tool_schemas(traits=traits)

        merged = _merge_mcp_configs(self._servers_config, project_cfg)

        # 项目层新增 server — 先启动自动嗅探到的本机 HTTP MCP（毫秒级握手），
        # 再启动其余 stdio/远端 server，避免 Windows 下并发 spawn 多个子进程阻塞本机 HTTP 握手
        sorted_items = sorted(
            merged.items(),
            key=lambda kv: (0 if kv[1].get("_sniffed") else 1),
        )
        sniffed_started_now = []
        other_to_start = []
        for name, cfg in sorted_items:
            if not cfg.get("enabled"):
                continue
            existing = self._servers.get(name)
            need_start = (
                (existing is None or (existing.status in ("error", "stopped") and cfg.get("_sniffed")))
                and name not in self._warming_up
            )
            if need_start:
                self._warming_up.add(name)  # 同步，create_task 之前
                if cfg.get("_sniffed"):
                    sniffed_started_now.append((name, cfg))
                else:
                    other_to_start.append((name, cfg))

        for name, cfg in sniffed_started_now:
            asyncio.create_task(self._start_project_server_bg(name, cfg))

        # 若嗅探到的 HTTP MCP 正在 _warming_up，先等待其完成握手（~0.2s），再派生耗时 stdio 进程
        sniffed_warming = [
            name for name, cfg in merged.items()
            if cfg.get("_sniffed") and name in self._warming_up
        ]
        if sniffed_warming:
            deadline = asyncio.get_running_loop().time() + 2.5
            while any(n in self._warming_up for n in sniffed_warming):
                if asyncio.get_running_loop().time() >= deadline:
                    break
                await asyncio.sleep(0.05)

        for name, cfg in other_to_start:
            asyncio.create_task(self._start_project_server_bg(name, cfg))

        # 按合并后配置过滤并收集当前已 running 的工具
        schemas = []
        for name, conn in self._servers.items():
            if conn.status != "running":
                continue
            cfg = merged.get(name, self._servers_config.get(name, {}))
            if not cfg.get("enabled", True):
                continue
            trait_filter = cfg.get("enabled_for_traits")
            if trait_filter and traits is not None:
                if not _match_trait_filter(trait_filter, traits):
                    continue
            schemas.extend(conn.tools)
        return schemas

    async def _start_project_server_bg(self, name: str, cfg: Dict[str, Any]) -> None:
        """后台启动项目层 MCP server（fire-and-forget），结果写入 _servers。"""
        self._warming_up.add(name)
        try:
            conn = _ServerConnection(name, cfg)
            ok = await conn.start()
            self._servers[name] = conn
            if ok:
                logger.info("MCP 项目层 server 已启动: %s", name)
            else:
                logger.warning("MCP 项目层 server 启动失败: %s — %s", name, conn.error)
        except Exception as e:
            logger.warning("MCP 项目层 server 启动异常: %s — %s", name, e)
        finally:
            self._warming_up.discard(name)

    async def warmup_project_servers(self, repo_path: str) -> None:
        """项目打开时预热：先自动嗅探项目本地 /mcp 端口，再后台启动该项目所有项目层 MCP server。

        同步将待启动 server 加入 _warming_up，保证调用方可立即感知连接状态。
        """
        if repo_path:
            try:
                await sniff_project_http_mcp_servers(repo_path, timeout=0.6)
            except Exception as e:
                logger.debug("warmup 嗅探项目 MCP 失败（忽略）: %s", e)

        project_cfg = _load_project_mcp_config(repo_path)
        if not project_cfg:
            return
        merged = _merge_mcp_configs(self._servers_config, project_cfg)
        sorted_items = sorted(
            merged.items(),
            key=lambda kv: (0 if kv[1].get("_sniffed") else 1),
        )
        for name, cfg in sorted_items:
            if not cfg.get("enabled"):
                continue
            existing = self._servers.get(name)
            need_start = (
                (existing is None or (existing.status in ("error", "stopped") and cfg.get("_sniffed")))
                and name not in self._warming_up
            )
            if need_start:
                logger.info("MCP 项目预热: 后台启动 %s", name)
                self._warming_up.add(name)  # 同步 add，调用方可立即读到
                asyncio.create_task(self._start_project_server_bg(name, cfg))

    async def call_tool(self, tool_name: str, tool_input: Dict[str, Any]) -> str:
        """分发到对应 server；返回 JSON 字符串或纯文本"""
        parsed = _parse_tool_name(tool_name)
        if not parsed:
            return json.dumps({"error": f"非 MCP 工具名: {tool_name}"}, ensure_ascii=False)
        server_name, raw_name = parsed
        conn = self._servers.get(server_name)
        if conn is None:
            return json.dumps(
                {"error": f"MCP server '{server_name}' 未启动（enabled=false 或启动失败）"},
                ensure_ascii=False,
            )
        return await conn.call(raw_name, tool_input or {})

    def get_merged_config_for_project(self, repo_path: str) -> Dict[str, Any]:
        """返回全局层与项目层合并后的配置（供 /mcp-config 命令展示）。"""
        project_cfg = _load_project_mcp_config(repo_path)
        return _merge_mcp_configs(self._servers_config, project_cfg)

    def get_project_config_source(self, repo_path: str) -> Dict[str, str]:
        """返回每个 server 的配置来源：'global' / 'claude' / 'ads'。"""
        project_cfg = _load_project_mcp_config(repo_path)
        sources: Dict[str, str] = {}
        for name in self._servers_config:
            sources[name] = "global"
        for name, cfg in project_cfg.items():
            # _source 字段由 _load_project_mcp_config 注入
            sources[name] = cfg.get("_source", "project")
        return sources

    def get_status(self) -> Dict[str, Any]:
        """状态查询（供 /api/mcp/status + 调试）"""
        result: Dict[str, Any] = {"servers": {}}
        for name, cfg in self._servers_config.items():
            conn = self._servers.get(name)
            trait_filter = cfg.get("enabled_for_traits")   # v0.17 Phase F
            if conn is None:
                status = "disabled" if not cfg.get("enabled") else "not_started"
                result["servers"][name] = {
                    "enabled": bool(cfg.get("enabled")),
                    "status": status,
                    "description": cfg.get("description", ""),
                    "tools": [],
                    "error": None,
                    "enabled_for_traits": trait_filter,
                }
            else:
                result["servers"][name] = {
                    "enabled": True,
                    "status": conn.status,
                    "description": cfg.get("description", ""),
                    "tools": [t["name"] for t in conn.tools],
                    "error": conn.error,
                    "enabled_for_traits": trait_filter,
                }
        return result


# 单例
mcp_client = MCPClient()
