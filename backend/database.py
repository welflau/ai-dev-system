"""
AI 自动开发系统 - 数据库管理
SQLite + aiosqlite 异步数据库操作
"""
import aiosqlite
import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from config import settings

logger = logging.getLogger("database")


class Database:
    """异步 SQLite 数据库管理器"""

    def __init__(self, db_path: str = None):
        self.db_path = db_path or settings.DB_PATH
        self._db: Optional[aiosqlite.Connection] = None
        self._write_lock = asyncio.Lock()  # 防止并发写冲突

    async def connect(self):
        """连接数据库"""
        # timeout=60 让 sqlite3 在锁冲突时最多等待 60 秒（高并发工单场景）
        self._db = await aiosqlite.connect(self.db_path, timeout=60)
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._db.execute("PRAGMA foreign_keys=ON")
        await self._db.execute("PRAGMA busy_timeout=60000")   # 60s 等待
        await self._db.execute("PRAGMA synchronous=NORMAL")   # WAL 模式下安全且更快
        await self._db.execute("PRAGMA wal_autocheckpoint=1000")  # 默认 1000 页，减少 checkpoint 频率
        await self._db.execute("PRAGMA cache_size=-32000")    # 32MB 页缓存，减少 I/O
        await self._db.commit()

    async def disconnect(self):
        """断开连接"""
        if self._db:
            await self._db.close()
            self._db = None

    async def init_tables(self):
        """初始化所有数据表"""
        async with self._write_lock:
            await self._db.executescript(SCHEMA_SQL)
            await self._db.commit()
        await self._migrate_blackboard_key()
        # 自动迁移：检测并添加缺失的列
        await self._auto_migrate()

    async def _migrate_blackboard_key(self):
        """旧黑板以会话为主键；保留每行原始内容，改为项目和会话联合主键。"""
        async with self.write_transaction() as conn:
            async with conn.execute("PRAGMA table_info(chat_blackboards)") as cursor:
                cols = await cursor.fetchall()
            key = [c["name"] for c in sorted(cols, key=lambda c: c["pk"]) if c["pk"]]
            if key == ["project_id", "session_id"]:
                return
            if key != ["session_id"]:
                raise RuntimeError("无法识别群聊黑板主键，未迁移")
            await conn.execute("ALTER TABLE chat_blackboards RENAME TO chat_blackboards_legacy")
            await conn.execute(BLACKBOARD_TABLE_SQL)
            await conn.execute("""
                INSERT INTO chat_blackboards(session_id, project_id, state_json, version, updated_at)
                SELECT session_id, project_id, state_json, version, updated_at FROM chat_blackboards_legacy
            """)
            await conn.execute("DROP TABLE chat_blackboards_legacy")
            await conn.execute(BLACKBOARD_INDEX_SQL)

    async def _auto_migrate(self):
        """自动检测并添加缺失的列（兼容旧数据库）"""
        migrations = [
            # (表名, 列名, 列定义)
            # L7 费用追踪
            ("llm_conversations", "cost_usd", "REAL DEFAULT 0"),
            # tool_audit_log 详情列（Phase 1A 增强）
            ("tool_audit_log", "input_summary",  "TEXT"),
            ("tool_audit_log", "output_summary", "TEXT"),
            ("tool_audit_log", "error_msg",      "TEXT"),
            ("cli_task_log",   "session_key",    "TEXT DEFAULT ''"),
            ("cli_task_log",   "session_label",  "TEXT DEFAULT ''"),
            ("projects", "git_repo_path", "TEXT"),            ("projects", "git_remote_url", "TEXT"),
            ("requirements", "milestone_id", "TEXT"),
            ("requirements", "estimated_days", "REAL"),
            ("requirements", "branch_name", "TEXT"),
            ("tickets", "verification_status", "TEXT DEFAULT 'pending'"),
            ("tickets", "verified_by", "TEXT"),
            ("tickets", "verification_date", "TEXT"),
            ("tickets", "verification_notes", "TEXT"),
            ("chat_messages", "images_json", "TEXT"),  # 聊天图片文件路径列表 JSON
            ("bugs", "fix_notes", "TEXT"),
            ("bugs", "version_id", "TEXT"),
            ("bugs", "ticket_id", "TEXT"),
            # v0.17 Trait-First 多项目类型支持
            ("projects", "traits", "TEXT DEFAULT '[]'"),          # JSON array: ["platform:web", ...]
            ("projects", "traits_confidence", "TEXT DEFAULT '{}'"),  # JSON: {trait: {score, source, evidence}}
            ("projects", "preset_id", "TEXT"),                     # 可选，建项目时选的 preset 名字
            # v0.17 卡壳诊断（BLOCKED 工单的 LLM 诊断结果）
            ("tickets", "diagnosis", "TEXT"),                      # JSON: {symptom, root_cause, severity, suggested_actions, ...}
            # v0.18 UE 项目配置（持久化到项目级别，避免每次卡片里重选）
            ("projects", "ue_engine_path", "TEXT"),                # 引擎根目录，如 "G:/EpicGames/UE_5.3"
            ("projects", "ue_engine_version", "TEXT"),             # 版本号冗余，如 "5.3.2"
            ("projects", "ue_engine_type", "TEXT"),                # "launcher" / "source_build"
            ("projects", "uproject_path", "TEXT"),                 # .uproject 相对仓库根路径
            ("projects", "ue_target_name", "TEXT"),                # 编译 target 名，如 "TestFPSEditor"
            ("projects", "ue_target_platform", "TEXT DEFAULT 'Win64'"),
            ("projects", "ue_target_config", "TEXT DEFAULT 'Development'"),
            # v0.19.1 action state 持久化：防止卡片刷新后被重复点击
            ("chat_messages", "action_state", "TEXT"),   # NULL / pending / executed / cancelled
            ("chat_messages", "action_result", "TEXT"),  # JSON：{executed_at, commit, template, ...}
            # v0.19.x 构建详情：存最后 8KB stdout，供"详情"弹窗显示
            ("ci_builds", "raw_output_tail", "TEXT"),
            ("ci_builds", "log_file_path", "TEXT"),  # 完整 stdout 文件路径（可选）
            # v0.19.x 工单面板"当前进度"区：让 UBT / Package 的 3-5 分钟等待有活性反馈
            ("tickets", "current_action", "TEXT"),              # "DevAgent.run_engine_compile"
            ("tickets", "current_action_started_at", "TEXT"),   # ISO 时间戳
            ("tickets", "current_action_latest_log", "TEXT"),   # 最近一行关键 log（<=200 字符）
            ("tickets", "current_action_updated_at", "TEXT"),   # 最近一次心跳时间
            # 多 Remote 管理
            ("projects", "git_remotes",     "TEXT DEFAULT '[]'"),      # JSON: [{name, url}, ...]
            ("projects", "git_push_remote", "TEXT DEFAULT 'origin'"),  # 默认 push 目标 remote 名
            # 知识库扫描路径配置
            ("projects", "knowledge_scan_paths", "TEXT DEFAULT '[]'"),  # JSON: [{path, enabled}]
            # v0.20+ Agent 知识库分层：agent_scope 标识文档适用的 Agent 类型
            ("knowledge_index", "agent_scope", "TEXT DEFAULT NULL"),
            # v0.20+ Insight 置信度：高置信度经验自动应用
            ("knowledge_index", "confidence", "TEXT DEFAULT NULL"),
            ("knowledge_index", "used_count", "INTEGER DEFAULT 0"),
            # v0.20 多会话管理
            ("chat_messages", "session_id", "TEXT DEFAULT 'default'"),  # 关联 chat_sessions.id
            # v0.20 思考步骤持久化：AI 调工具时的思考日志，刷新后可恢复
            ("chat_messages", "thinking_json", "TEXT"),  # JSON array: [{tool, args_hint, summary, step}, ...]
            # 每条 assistant 消息快照当时 LLM 配置，历史头像不随全局配置漂移
            ("chat_messages", "api_format", "TEXT"),   # anthropic / openai / cli
            ("chat_messages", "cli_type", "TEXT"),     # claude / codebuddy / cursor / ...
            ("chat_messages", "llm_model", "TEXT"),    # 当时实际使用的模型名
            # 手动挡模式：auto=自动挡（工单流转+自动commit），manual=手动挡（纯对话+不自动commit）
            ("projects", "mode", "TEXT NOT NULL DEFAULT 'auto'"),
            # 多路径配置：JSON [{path, vcs, auto_detected, writable, label}]
            ("projects", "extra_paths", "TEXT NOT NULL DEFAULT '[]'"),
            # ConfigPack：已安装 Pack 名称列表 JSON（冗余，便于快速展示）
            ("projects", "installed_packs", "TEXT NOT NULL DEFAULT '[]'"),
            # Session Resume：会话状态跟踪（active / completed / poisoned）
            ("chat_sessions", "last_status", "TEXT NOT NULL DEFAULT 'active'"),
            ("chat_sessions", "last_active_at", "TEXT"),
            ("chat_sessions", "message_count", "INTEGER NOT NULL DEFAULT 0"),
            # Session Resume CLI 模式：存储 CLI 返回的 session_id，用于 --resume 恢复
            ("chat_sessions", "cli_session_id", "TEXT"),
            # 时间轴评论关联到具体 log 条目
            ("ticket_comments", "reply_to_log_id", "TEXT"),
            # agent 回复关联到被回复的 human 评论
            ("ticket_comments", "reply_to_comment_id", "TEXT"),
            # 工具调用步骤摘要（chat_with_tools 全程记录，避免 messages 截断丢失）
            ("llm_conversations", "tools_json", "TEXT"),
            # AI 生图导入 UE 后的内部路径，如 /Game/Textures/AI/T_IMG_abc
            ("art_assets", "ue_path", "TEXT NOT NULL DEFAULT ''"),
            # 会话-工单双向链接：记录需求/工单由哪条 chat_messages 创建
            ("requirements", "source_message_id", "TEXT"),
            ("requirements", "source_session_id",  "TEXT"),
            ("tickets",      "source_message_id", "TEXT"),
            ("tickets",      "source_session_id",  "TEXT"),
            # 三层融合：规范层 + 变更追踪
            ("ticket_logs",  "layer", "TEXT DEFAULT 'harness'"),  # spec/discipline/harness
            ("tickets",      "openspec_stage",  "TEXT"),          # proposed/applied/verified/archived
            ("tickets",      "spec_version",    "INTEGER DEFAULT 1"),
            ("tickets",      "change_count",    "INTEGER DEFAULT 0"),
            ("tickets",      "source_ticket_id","TEXT"),           # breaking change 来源工单
            # 一次对话 = 一个 turn_id。用户发一条消息，后面所有 LLM 调用（含
            # Compaction 这种嵌套调用）和工具调用都挂同一个 turn_id，三张表能
            # JOIN 出完整一轮。区分同一轮里的不同调用靠 action，不靠 turn_id。
            ("llm_conversations", "turn_id",    "TEXT"),
            ("tool_audit_log",    "turn_id",    "TEXT"),
            # started_at：调用开始时间，供时间轴计算用。
            # 落库时机是调用结束后，所以值是 created_at 往前推 duration_ms 倒推出来的。
            # 没有起点就画不出「这一步耗了多久、和下一步有没有重叠」，时间轴必须有。
            ("llm_conversations", "started_at", "TEXT"),
            ("tool_audit_log",    "started_at", "TEXT"),
            # chat_messages 也挂 turn_id：trace 页面要把「用户这条消息」和「后面产生
            # 的 LLM/工具调用」JOIN 起来，只能靠这个字段。以前只靠 created_at 的时间
            # 窗口去猜哪条 LLM 属于哪条消息，同一秒发两条就散架了。
            ("chat_messages", "turn_id", "TEXT"),
            # 多 Agent 群聊黑板（Phase 1）：发言人与消息类型
            # speaker = 谁说的（user / DevAgent / OrchestratorAgent / converger ...）
            # kind    = message(普通) / utterance(群聊发言) / system(收敛小结)
            ("chat_messages", "speaker", "TEXT"),
            ("chat_messages", "kind", "TEXT DEFAULT 'message'"),
            # 会话来源标记：chat=AI助手 / group=群聊会议（AI助手 历史加载要排除 group）
            ("chat_sessions", "source", "TEXT DEFAULT 'chat'"),
            # 会话生图完成后回挂 session_materials
            ("image_requests", "session_id", "TEXT"),
            ("image_requests", "message_id", "TEXT"),
            # v0.20 产物总线：artifacts 表增列（语义见 SCHEMA_SQL 里 artifacts 的注释）。
            #
            # 为什么走 _auto_migrate 而不是只写 SCHEMA_SQL：老库的 artifacts 表已存在，
            # `CREATE TABLE IF NOT EXISTS` 对它是 no-op，新列不会被补上。两边都写才覆盖
            # 新库与老库。反过来，**不能给这几列建索引**（哪怕放在 SCHEMA_SQL 里）——
            # init_tables 是先 executescript 再迁移，老库跑到 `CREATE INDEX ... (kind)`
            # 时该列尚不存在，而 executescript 一条语句失败会整段中止，其后所有建表全废。
            # 见本文件 ticket_command_log 上方那段警告。
            #
            # 存量 2246 条的 kind/mime/produced_by 全是 NULL、size_bytes 为 0。
            # 不回填 kind=type：回填等于声称老产物符合 kinds.yaml 的 file 存储契约，
            # 而它们的内容其实在 content 列里。读取侧统一用 COALESCE(kind, type)。
            ("artifacts", "kind",        "TEXT"),
            ("artifacts", "mime",        "TEXT"),
            ("artifacts", "size_bytes",  "INTEGER DEFAULT 0"),
            ("artifacts", "produced_by", "TEXT"),
            # 工单/需求级 AI 生图开关：用户在创建卡片上勾选，覆盖 SOP 的 use_aigc 默认
            ("tickets", "use_aigc", "INTEGER DEFAULT 0"),
            ("requirements", "use_aigc", "INTEGER DEFAULT 0"),
            # 当前派单，旧工单保留 NULL。
            ("tickets", "active_run_id", "TEXT"),
            # 生图回填：AIGC 完成后把真图覆盖到 ArtistAgent 的占位图路径
            ("image_requests", "callback_media_path", "TEXT"),
        ]
        async with self._write_lock:
            for table, column, col_def in migrations:
                cursor = await self._db.execute(f"PRAGMA table_info({table})")
                columns = [row[1] for row in await cursor.fetchall()]
                if column not in columns:
                    await self._db.execute(
                        f"ALTER TABLE {table} ADD COLUMN {column} {col_def}"
                    )
                    logger.info("数据库迁移: 已添加列 %s.%s (%s)", table, column, col_def)
            # 普通改态使旧派单失效；派单本身会在同一条 UPDATE 换上新批次。
            # 放在补列之后，使旧库也能安装触发器。仅写描述/心跳不触发。
            await self._db.execute("""
                CREATE TRIGGER IF NOT EXISTS tickets_invalidate_run_on_status_change
                AFTER UPDATE OF status ON tickets
                WHEN OLD.status IS NOT NEW.status AND NEW.active_run_id IS NOT NULL
                     AND OLD.active_run_id IS NEW.active_run_id
                BEGIN
                    UPDATE tickets SET active_run_id = NULL WHERE id = NEW.id;
                END
            """)
            await self._db.commit()

        # 群聊会话标记回填：含群聊发言（kind=utterance）的会话归为 group，
        # 避免 AI助手 的「最近会话」回退把群聊会话当成自己的加载出来
        try:
            await self._db.execute(
                """UPDATE chat_sessions SET source='group'
                   WHERE id IN (SELECT DISTINCT session_id FROM chat_messages WHERE kind='utterance')"""
            )
            await self._db.commit()
        except Exception as e:
            logger.warning("群聊会话标记回填失败（忽略）: %s", e)

        # v0.20 多会话：为现有消息补建 default session 记录
        await self._ensure_default_sessions()
        # v0.20 全局聊天消息占位 project（绕开 FK 约束）
        await self._ensure_global_project()

    async def _ensure_default_sessions(self):
        """为每个 project_id 的历史消息创建 default 会话（向后兼容）"""
        from utils import now_iso
        cursor = await self._db.execute(
            "SELECT DISTINCT project_id FROM chat_messages WHERE session_id = 'default' OR session_id IS NULL"
        )
        project_ids = [r[0] for r in await cursor.fetchall()]
        async with self._write_lock:
            for pid in project_ids:
                existing = await self._db.execute(
                    "SELECT id FROM chat_sessions WHERE id = 'default' AND (project_id = ? OR project_id IS NULL)",
                    (pid,)
                )
                if not await existing.fetchone():
                    now = now_iso()
                    await self._db.execute(
                        "INSERT OR IGNORE INTO chat_sessions (id, project_id, title, created_at, updated_at) VALUES (?,?,?,?,?)",
                        (f"default_{pid}", pid, "历史对话", now, now)
                    )
            # 全局会话（project_id IS NULL）的 default session
            existing = await self._db.execute(
                "SELECT id FROM chat_sessions WHERE id = 'default_global'"
            )
            if not await existing.fetchone():
                now = now_iso()
                await self._db.execute(
                    "INSERT OR IGNORE INTO chat_sessions (id, project_id, title, created_at, updated_at) VALUES (?,?,?,?,?)",
                    ("default_global", None, "历史对话", now, now)
                )
            await self._db.commit()

    async def _ensure_global_project(self):
        """为全局聊天消息创建占位 project（id='__global__'），满足 FK 约束"""
        from utils import now_iso
        existing = await self._db.execute("SELECT id FROM projects WHERE id = '__global__'")
        if not await existing.fetchone():
            now = now_iso()
            async with self._write_lock:
                await self._db.execute(
                    "INSERT OR IGNORE INTO projects (id, name, description, status, tech_stack, config, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                    ("__global__", "__global__", "全局聊天占位（系统内部用）", "hidden", "", "{}", now, now)
                )
                await self._db.commit()

    # ==================== 通用 CRUD ====================

    @asynccontextmanager
    async def write_transaction(self):
        """在同一写锁内提交一组 SQL；调用方通过返回的连接执行语句。"""
        async with self._write_lock:
            if self._db.in_transaction:
                raise RuntimeError("写连接已有未结束的事务")
            try:
                await self._db.execute("BEGIN IMMEDIATE")
                yield self._db
                await self._db.commit()
            except BaseException:
                await self._db.rollback()
                raise

    async def execute(self, sql: str, params: tuple = ()) -> aiosqlite.Cursor:
        """执行 SQL（写操作加锁，database is locked 时自动重试 3 次）"""
        for attempt in range(4):
            try:
                async with self._write_lock:
                    cursor = await self._db.execute(sql, params)
                    await self._db.commit()
                    return cursor
            except Exception as e:
                if "database is locked" in str(e) and attempt < 3:
                    await asyncio.sleep(0.3 * (attempt + 1))
                    continue
                raise

    async def fetch_one(self, sql: str, params: tuple = ()) -> Optional[Dict]:
        """查询单条（读操作不加锁）"""
        cursor = await self._db.execute(sql, params)
        row = await cursor.fetchone()
        if row:
            return dict(row)
        return None

    async def fetch_all(self, sql: str, params: tuple = ()) -> List[Dict]:
        """查询多条（读操作不加锁）"""
        cursor = await self._db.execute(sql, params)
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    async def insert(self, table: str, data: Dict[str, Any]) -> str:
        """插入数据（database is locked 时自动重试 3 次）"""
        columns = ", ".join(data.keys())
        placeholders = ", ".join(["?"] * len(data))
        sql = f"INSERT INTO {table} ({columns}) VALUES ({placeholders})"
        for attempt in range(4):
            try:
                async with self._write_lock:
                    await self._db.execute(sql, tuple(data.values()))
                    await self._db.commit()
                break
            except Exception as e:
                if "database is locked" in str(e) and attempt < 3:
                    await asyncio.sleep(0.3 * (attempt + 1))
                    continue
                raise
        return data.get("id", "")

    async def update(self, table: str, data: Dict[str, Any], where: str, params: tuple = ()) -> int:
        """更新数据"""
        set_clause = ", ".join([f"{k} = ?" for k in data.keys()])
        sql = f"UPDATE {table} SET {set_clause} WHERE {where}"
        async with self._write_lock:
            cursor = await self._db.execute(sql, tuple(data.values()) + params)
            await self._db.commit()
        return cursor.rowcount

    async def delete(self, table: str, where: str, params: tuple = ()) -> int:
        """删除数据"""
        sql = f"DELETE FROM {table} WHERE {where}"
        async with self._write_lock:
            cursor = await self._db.execute(sql, tuple(params))
            await self._db.commit()
        return cursor.rowcount


# ==================== 数据库 Schema ====================

BLACKBOARD_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS chat_blackboards (
    session_id  TEXT,
    project_id  TEXT NOT NULL,
    state_json  TEXT NOT NULL,
    version     INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY(project_id, session_id)
);"""
BLACKBOARD_INDEX_SQL = "CREATE INDEX IF NOT EXISTS idx_chat_blackboards_project ON chat_blackboards(project_id);"

SCHEMA_SQL = """
-- ============================================================
-- 项目表
-- ============================================================
CREATE TABLE IF NOT EXISTS projects (
    id                 TEXT PRIMARY KEY,
    name               TEXT NOT NULL,
    description        TEXT,
    status             TEXT NOT NULL DEFAULT 'active',
    tech_stack         TEXT,
    config             TEXT,
    git_repo_path      TEXT,
    git_remote_url     TEXT,
    traits             TEXT DEFAULT '[]',   -- v0.17: JSON array of trait strings
    traits_confidence  TEXT DEFAULT '{}',   -- v0.17: JSON {trait: {score, source, evidence}}
    preset_id          TEXT,                -- v0.17: 可选，建项目时的 preset 引用
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

-- ============================================================
-- 需求单表
-- ============================================================
CREATE TABLE IF NOT EXISTS requirements (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(id),
    title           TEXT NOT NULL,
    description     TEXT NOT NULL,
    priority        TEXT NOT NULL DEFAULT 'medium',
    status          TEXT NOT NULL DEFAULT 'submitted',
    submitter       TEXT DEFAULT 'user',
    prd_content     TEXT,
    module          TEXT,
    tags            TEXT,
    estimated_hours REAL,
    actual_hours    REAL,
    milestone_id    TEXT REFERENCES milestones(id),
    estimated_days  REAL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    completed_at    TEXT
);

-- ============================================================
-- 工单/任务单表（核心）
-- ============================================================
CREATE TABLE IF NOT EXISTS tickets (
    id              TEXT PRIMARY KEY,
    requirement_id  TEXT NOT NULL REFERENCES requirements(id),
    project_id      TEXT NOT NULL REFERENCES projects(id),
    parent_ticket_id TEXT REFERENCES tickets(id),
    title           TEXT NOT NULL,
    description     TEXT,
    type            TEXT NOT NULL DEFAULT 'feature',
    module          TEXT,
    priority        INTEGER NOT NULL DEFAULT 3,
    sort_order      INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'pending',
    assigned_agent  TEXT,
    active_run_id   TEXT,
    current_owner   TEXT,
    estimated_hours REAL,
    actual_hours    REAL,
    estimated_completion TEXT,
    dependencies    TEXT,
    result          TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    started_at      TEXT,
    completed_at    TEXT
);

-- ============================================================
-- 子任务表
-- ============================================================
CREATE TABLE IF NOT EXISTS subtasks (
    id              TEXT PRIMARY KEY,
    ticket_id       TEXT NOT NULL REFERENCES tickets(id),
    title           TEXT NOT NULL,
    description     TEXT,
    status          TEXT NOT NULL DEFAULT 'pending',
    assigned_agent  TEXT,
    sort_order      INTEGER NOT NULL DEFAULT 0,
    result          TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    completed_at    TEXT
);

-- ============================================================
-- 工单操作日志表（全流程可追溯）
-- ============================================================
CREATE TABLE IF NOT EXISTS ticket_logs (
    id              TEXT PRIMARY KEY,
    ticket_id       TEXT REFERENCES tickets(id),
    subtask_id      TEXT REFERENCES subtasks(id),
    requirement_id  TEXT REFERENCES requirements(id),
    project_id      TEXT NOT NULL REFERENCES projects(id),
    agent_type      TEXT,
    action          TEXT NOT NULL,
    from_status     TEXT,
    to_status       TEXT,
    detail          TEXT,
    level           TEXT NOT NULL DEFAULT 'info',
    created_at      TEXT NOT NULL
);

-- ============================================================
-- 工单评论表（人工指令 + Agent 阶段总结）
-- ============================================================
CREATE TABLE IF NOT EXISTS ticket_comments (
    id               TEXT PRIMARY KEY,
    ticket_id        TEXT NOT NULL REFERENCES tickets(id),
    project_id       TEXT NOT NULL REFERENCES projects(id),
    author           TEXT NOT NULL,
    author_type      TEXT NOT NULL DEFAULT 'human',
    content          TEXT NOT NULL,
    phase            TEXT,
    reply_to_log_id  TEXT,
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ticket_comments_ticket
    ON ticket_comments(ticket_id, created_at);

-- ============================================================
-- 产物表
--
-- 两套存储形态并存（词表在 backend/artifacts/kinds.yaml 用 storage 字段标注）：
--   inline（老路径）— 内容直接进 content 列。orchestrator.py 的 13 处 db.insert
--                    都是这样，content 存 result_json，被 _build_context 反序列化
--                    成 context["architecture"] / ["dev_result"] / ["test_result"]。
--   file（新框架）— 内容落盘到 <repo>/artifacts/...，本表只存 path 索引，
--                  content 为 NULL。二进制产物（图/音/视频）只能是这种。
--
-- type vs kind：type 是历史字段，14 个取值散落在各处硬编码 SQL 里
-- （如 actions/write_ux_design.py:58 的 `WHERE type='prd'`）。kind 是新框架的
-- 语义主键，受 kinds.yaml 词表约束。ArtifactStore.put 对新产物**双写两列**，
-- 让老查询也能命中；读取侧用 COALESCE(kind, type) —— 存量 2246 条的 kind 全是 NULL。
-- ============================================================
CREATE TABLE IF NOT EXISTS artifacts (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(id),
    requirement_id  TEXT REFERENCES requirements(id),
    ticket_id       TEXT REFERENCES tickets(id),
    type            TEXT NOT NULL,
    name            TEXT,
    path            TEXT,
    content         TEXT,
    metadata        TEXT,
    created_at      TEXT NOT NULL,
    -- v0.20 产物总线（新库直接带上；老库由 _auto_migrate 补）
    kind            TEXT,                      -- kinds.yaml 登记的 kind，新产物必填
    mime            TEXT,                      -- MIME 类型，二进制产物靠它区分
    size_bytes      INTEGER DEFAULT 0,         -- 文件字节数（inline 产物恒 0）
    produced_by     TEXT                       -- skill_id 或 agent_name
);

-- ============================================================
-- LLM 会话记录表
-- ============================================================
CREATE TABLE IF NOT EXISTS llm_conversations (
    id              TEXT PRIMARY KEY,
    ticket_id       TEXT REFERENCES tickets(id),
    requirement_id  TEXT REFERENCES requirements(id),
    project_id      TEXT REFERENCES projects(id),
    agent_type      TEXT,
    action          TEXT,
    messages        TEXT NOT NULL,
    response        TEXT,
    model           TEXT,
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    duration_ms     INTEGER,
    status          TEXT NOT NULL DEFAULT 'success',
    error           TEXT,
    created_at      TEXT NOT NULL
);

-- ============================================================
-- 工单执行命令表（Pipeline 配置 Tab）
-- ============================================================
CREATE TABLE IF NOT EXISTS ticket_commands (
    id              TEXT PRIMARY KEY,
    ticket_id       TEXT REFERENCES tickets(id),
    requirement_id  TEXT REFERENCES requirements(id),
    project_id      TEXT NOT NULL REFERENCES projects(id),
    agent_type      TEXT NOT NULL,
    action          TEXT NOT NULL,
    step_order      INTEGER NOT NULL DEFAULT 0,
    command_type    TEXT NOT NULL,
    command         TEXT NOT NULL,
    result          TEXT,
    status          TEXT NOT NULL DEFAULT 'success',
    duration_ms     INTEGER,
    created_at      TEXT NOT NULL
);

-- ============================================================
-- 里程碑表（Roadmap Milestones）
-- ============================================================
CREATE TABLE IF NOT EXISTS milestones (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(id),
    title           TEXT NOT NULL,
    description     TEXT,
    sort_order      INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'planned',
    planned_start   TEXT,
    planned_end     TEXT,
    actual_start    TEXT,
    actual_end      TEXT,
    source          TEXT NOT NULL DEFAULT 'ai_generated',
    progress        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

-- ============================================================
-- 聊天会话表（多会话管理 v0.20）
-- ============================================================
CREATE TABLE IF NOT EXISTS chat_sessions (
    id          TEXT PRIMARY KEY,
    project_id  TEXT,                    -- NULL = 全局会话（项目列表页）
    title       TEXT NOT NULL,           -- 首条用户消息前 30 字，自动生成
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_sessions_project ON chat_sessions(project_id);

-- ============================================================
-- 自动化任务表
-- ============================================================
CREATE TABLE IF NOT EXISTS automation_tasks (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(id),
    name            TEXT NOT NULL,
    description     TEXT,
    prompt          TEXT NOT NULL,
    model           TEXT NOT NULL DEFAULT 'auto',
    schedule_type   TEXT NOT NULL DEFAULT 'daily',  -- daily | interval | once
    cron_expr       TEXT,
    schedule_label  TEXT,
    valid_from      TEXT,
    valid_until     TEXT,
    enabled         INTEGER NOT NULL DEFAULT 1,
    next_run_at     TEXT,
    last_run_at     TEXT,
    last_run_status TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_automation_tasks_project ON automation_tasks(project_id);
CREATE INDEX IF NOT EXISTS idx_automation_tasks_next_run ON automation_tasks(next_run_at, enabled);

-- ============================================================
-- 自动化执行记录表
-- ============================================================
CREATE TABLE IF NOT EXISTS automation_runs (
    id           TEXT PRIMARY KEY,
    task_id      TEXT NOT NULL REFERENCES automation_tasks(id) ON DELETE CASCADE,
    status       TEXT NOT NULL DEFAULT 'running',  -- running | success | failed
    triggered_by TEXT NOT NULL DEFAULT 'auto',     -- auto | manual
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    duration_ms  INTEGER,
    result_msg   TEXT,
    error_msg    TEXT,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_automation_runs_task ON automation_runs(task_id, created_at);

-- ============================================================
-- 聊天消息表（全局聊天历史）
-- ============================================================
CREATE TABLE IF NOT EXISTS chat_messages (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(id),
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    action_type     TEXT,
    action_data     TEXT,
    created_at      TEXT NOT NULL
);

-- ============================================================
-- 多 Agent 群聊黑板表（Phase 1）：session 维度的共享分区状态
-- ============================================================
""" + BLACKBOARD_TABLE_SQL + BLACKBOARD_INDEX_SQL + """

-- ============================================================
-- BUG 表
-- ============================================================
CREATE TABLE IF NOT EXISTS bugs (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(id),
    requirement_id  TEXT REFERENCES requirements(id),
    title           TEXT NOT NULL,
    description     TEXT NOT NULL,
    priority        TEXT NOT NULL DEFAULT 'medium',
    status          TEXT NOT NULL DEFAULT 'open',
    version_id      TEXT,
    fix_notes       TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    fixed_at        TEXT
);

-- ============================================================
-- CI/CD 构建记录表
-- ============================================================
CREATE TABLE IF NOT EXISTS ci_builds (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(id),
    build_type      TEXT NOT NULL,
    branch          TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    trigger         TEXT NOT NULL DEFAULT 'auto',
    commit_hash     TEXT,
    merge_commit    TEXT,
    build_log       TEXT,
    error_message   TEXT,
    started_at      TEXT,
    completed_at    TEXT,
    created_at      TEXT NOT NULL
);

-- ============================================================
-- 项目环境表（dev / test / prod）
-- ============================================================
CREATE TABLE IF NOT EXISTS project_environments (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(id),
    env_type        TEXT NOT NULL,
    branch          TEXT,
    deploy_path     TEXT,
    port            INTEGER,
    status          TEXT NOT NULL DEFAULT 'inactive',
    url             TEXT,
    last_commit     TEXT,
    last_deployed_at TEXT,
    created_at      TEXT NOT NULL
);

-- ============================================================
-- 失败案例库（Failure Library）
-- 跨工单反思学习：捕获 Reflexion 产出的失败反思，供未来相似场景检索
-- 详见 docs/20260420_02_失败案例库实现方案.md
-- ============================================================
CREATE TABLE IF NOT EXISTS failure_cases (
    id                   TEXT PRIMARY KEY,
    project_id           TEXT,
    requirement_id       TEXT,
    ticket_id            TEXT,
    agent_type           TEXT NOT NULL,
    module               TEXT,
    failure_type         TEXT NOT NULL,
    ticket_title         TEXT,
    ticket_description   TEXT,
    root_cause           TEXT NOT NULL,
    missed_requirements  TEXT,
    strategy_change      TEXT,
    specific_changes     TEXT,
    confidence           REAL DEFAULT 0.5,
    keywords             TEXT,
    resolved             INTEGER DEFAULT 0,
    resolved_at          TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);

-- ============================================================
-- 索引
-- ============================================================
CREATE INDEX IF NOT EXISTS idx_requirements_project ON requirements(project_id);
CREATE INDEX IF NOT EXISTS idx_requirements_status ON requirements(status);
CREATE INDEX IF NOT EXISTS idx_tickets_requirement ON tickets(requirement_id);
CREATE INDEX IF NOT EXISTS idx_tickets_project ON tickets(project_id);
CREATE INDEX IF NOT EXISTS idx_tickets_parent ON tickets(parent_ticket_id);
CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status);
CREATE INDEX IF NOT EXISTS idx_tickets_module ON tickets(module);
CREATE INDEX IF NOT EXISTS idx_tickets_assigned ON tickets(assigned_agent);
CREATE INDEX IF NOT EXISTS idx_subtasks_ticket ON subtasks(ticket_id);
CREATE INDEX IF NOT EXISTS idx_ticket_logs_ticket ON ticket_logs(ticket_id);
CREATE INDEX IF NOT EXISTS idx_ticket_logs_requirement ON ticket_logs(requirement_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_ticket ON artifacts(ticket_id);
CREATE INDEX IF NOT EXISTS idx_llm_conversations_ticket ON llm_conversations(ticket_id);
CREATE INDEX IF NOT EXISTS idx_llm_conversations_requirement ON llm_conversations(requirement_id);
CREATE INDEX IF NOT EXISTS idx_llm_conversations_project ON llm_conversations(project_id);
CREATE INDEX IF NOT EXISTS idx_ticket_commands_ticket ON ticket_commands(ticket_id);
CREATE INDEX IF NOT EXISTS idx_ticket_commands_requirement ON ticket_commands(requirement_id);
CREATE INDEX IF NOT EXISTS idx_chat_messages_project ON chat_messages(project_id);
CREATE INDEX IF NOT EXISTS idx_milestones_project ON milestones(project_id);
CREATE INDEX IF NOT EXISTS idx_milestones_status ON milestones(status);
CREATE INDEX IF NOT EXISTS idx_failure_cases_lookup
    ON failure_cases(agent_type, module, failure_type, resolved);
CREATE INDEX IF NOT EXISTS idx_failure_cases_ticket ON failure_cases(ticket_id);
CREATE INDEX IF NOT EXISTS idx_failure_cases_project ON failure_cases(project_id);
CREATE INDEX IF NOT EXISTS idx_requirements_milestone ON requirements(milestone_id);
CREATE INDEX IF NOT EXISTS idx_ci_builds_project ON ci_builds(project_id);
CREATE INDEX IF NOT EXISTS idx_ci_builds_status ON ci_builds(status);
CREATE INDEX IF NOT EXISTS idx_ci_builds_type ON ci_builds(build_type);
CREATE INDEX IF NOT EXISTS idx_project_environments_project ON project_environments(project_id);
CREATE INDEX IF NOT EXISTS idx_bugs_project ON bugs(project_id);
CREATE INDEX IF NOT EXISTS idx_bugs_status ON bugs(status);
CREATE INDEX IF NOT EXISTS idx_bugs_requirement ON bugs(requirement_id);

-- ============================================================
-- 知识库全文索引（FTS5）
-- ============================================================
CREATE TABLE IF NOT EXISTS knowledge_index (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  TEXT,
    filename    TEXT NOT NULL,
    content     TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    agent_scope TEXT DEFAULT NULL,  -- NULL/ALL/planner/ux/art/dev/arch/test/review
    confidence  TEXT DEFAULT NULL,  -- high/medium/low（高置信经验自动应用）
    used_count  INTEGER DEFAULT 0,  -- 被引用次数
    UNIQUE(project_id, filename)
);

-- ============================================================
-- 领域知识表（来自 G_DesignKnowledge/，全局共享）
-- ============================================================

CREATE TABLE IF NOT EXISTS planning_knowledge (
    id          TEXT PRIMARY KEY,
    filename    TEXT NOT NULL UNIQUE,   -- 相对于 G_DesignKnowledge/ 的路径
    title       TEXT NOT NULL,
    category    TEXT,                   -- games / apps / universal
    subcategory TEXT,                   -- rpg / fps / ecommerce 等
    tags        TEXT,                   -- JSON 数组
    content     TEXT NOT NULL,
    summary     TEXT,                   -- 200字摘要
    updated_at  TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS planning_knowledge_fts USING fts5(
    title,
    content,
    content='planning_knowledge',
    content_rowid='rowid',
    tokenize='trigram'
);

CREATE TABLE IF NOT EXISTS ux_knowledge (
    id TEXT PRIMARY KEY, filename TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
    category TEXT, tags TEXT, content TEXT NOT NULL, summary TEXT, updated_at TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS ux_knowledge_fts USING fts5(
    title, content, content='ux_knowledge', content_rowid='rowid', tokenize='trigram'
);

CREATE TABLE IF NOT EXISTS engineering_knowledge (
    id TEXT PRIMARY KEY, filename TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
    category TEXT, tags TEXT, content TEXT NOT NULL, summary TEXT, updated_at TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS engineering_knowledge_fts USING fts5(
    title, content, content='engineering_knowledge', content_rowid='rowid', tokenize='trigram'
);

CREATE TABLE IF NOT EXISTS design_knowledge (
    id TEXT PRIMARY KEY, filename TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
    category TEXT, tags TEXT, content TEXT NOT NULL, summary TEXT, updated_at TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS design_knowledge_fts USING fts5(
    title, content, content='design_knowledge', content_rowid='rowid', tokenize='trigram'
);

CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
    content,
    content=knowledge_index,
    content_rowid=id,
    tokenize="trigram"
);

CREATE TRIGGER IF NOT EXISTS knowledge_fts_ai
  AFTER INSERT ON knowledge_index BEGIN
    INSERT INTO knowledge_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TRIGGER IF NOT EXISTS knowledge_fts_au
  AFTER UPDATE ON knowledge_index BEGIN
    INSERT INTO knowledge_fts(knowledge_fts, rowid, content) VALUES ('delete', old.id, old.content);
    INSERT INTO knowledge_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TRIGGER IF NOT EXISTS knowledge_fts_ad
  AFTER DELETE ON knowledge_index BEGIN
    INSERT INTO knowledge_fts(knowledge_fts, rowid, content) VALUES ('delete', old.id, old.content);
END;

-- ============================================================
-- 工单历史全文索引（FTS5，internal content）
-- ============================================================
CREATE VIRTUAL TABLE IF NOT EXISTS tickets_fts USING fts5(
    search_text,
    ticket_id UNINDEXED,
    project_id UNINDEXED,
    tokenize="trigram"
);

-- ============================================================
-- Agent Memory（跨会话持久化记忆）
-- ============================================================
CREATE TABLE IF NOT EXISTS agent_memory (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL,
    type         TEXT NOT NULL,      -- decision / handoff / project_status / insight
    agent_type   TEXT,               -- 产生记忆的 Agent
    title        TEXT NOT NULL,      -- 简短标题（供检索展示）
    content      TEXT NOT NULL,      -- JSON 详情
    tags         TEXT DEFAULT '[]',  -- JSON 数组，用于检索
    requirement_id TEXT,             -- 关联需求
    ticket_id    TEXT,               -- 关联工单
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_memory_project ON agent_memory(project_id);
CREATE INDEX IF NOT EXISTS idx_agent_memory_type    ON agent_memory(project_id, type);

-- FTS5 全文搜索（比 LIKE 更精准，支持前缀匹配和相关性排序）
CREATE VIRTUAL TABLE IF NOT EXISTS agent_memory_fts USING fts5(
    title,
    content,
    tags,
    content=agent_memory,
    content_rowid=rowid,
    tokenize="trigram"
);

CREATE TRIGGER IF NOT EXISTS agent_memory_fts_ai
  AFTER INSERT ON agent_memory BEGIN
    INSERT INTO agent_memory_fts(rowid, title, content, tags)
    VALUES (new.rowid, new.title, new.content, new.tags);
END;

CREATE TRIGGER IF NOT EXISTS agent_memory_fts_au
  AFTER UPDATE ON agent_memory BEGIN
    INSERT INTO agent_memory_fts(agent_memory_fts, rowid, title, content, tags)
    VALUES ('delete', old.rowid, old.title, old.content, old.tags);
    INSERT INTO agent_memory_fts(rowid, title, content, tags)
    VALUES (new.rowid, new.title, new.content, new.tags);
END;

CREATE TRIGGER IF NOT EXISTS agent_memory_fts_ad
  AFTER DELETE ON agent_memory BEGIN
    INSERT INTO agent_memory_fts(agent_memory_fts, rowid, title, content, tags)
    VALUES ('delete', old.rowid, old.title, old.content, old.tags);
END;

-- ============================================================
-- 美术资产库（G_ArtRes manifest 同步，全局共享）
-- ============================================================
CREATE TABLE IF NOT EXISTS art_assets (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    description  TEXT DEFAULT '',
    tags         TEXT NOT NULL DEFAULT '[]',  -- JSON 数组
    type         TEXT NOT NULL,               -- icon/illustration/photo/sprite/tileset/audio
    style        TEXT DEFAULT '',             -- flat/outline/filled/realistic/pixel
    format       TEXT NOT NULL DEFAULT 'svg', -- svg/png/jpg/mp3/ogg
    width        INTEGER,
    height       INTEGER,
    file_path    TEXT NOT NULL DEFAULT '',    -- 相对于 G_ArtRes 根目录
    source       TEXT DEFAULT '',             -- iconify/kenney/pexels/ai_generated/manual
    source_ref   TEXT DEFAULT '',             -- 来源库 ID（如 "lucide:home"）
    source_url   TEXT DEFAULT '',
    project_scope TEXT DEFAULT 'global',      -- global 或 project_id
    used_count   INTEGER DEFAULT 0,
    last_used_at TEXT,
    added_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_art_assets_type   ON art_assets(type);
CREATE INDEX IF NOT EXISTS idx_art_assets_source ON art_assets(source);

-- ============================================================
-- 图片生成请求队列（ImageAgent 异步处理）
-- ============================================================
CREATE TABLE IF NOT EXISTS image_requests (
    id              TEXT PRIMARY KEY,           -- IMG-xxxxxxxx
    project_id      TEXT,
    ticket_id       TEXT,
    requester       TEXT,                       -- 请求方 Agent 类型
    prompt          TEXT NOT NULL,              -- 生图描述
    engine          TEXT DEFAULT 'gemini',      -- gemini / gemini2 / jimeng / midjourney
    style           TEXT,                       -- illustration / photo / icon / ui-mockup
    aspect_ratio    TEXT DEFAULT '1:1',         -- 16:9 / 1:1 / 9:16 等
    image_size      TEXT DEFAULT '2K',
    callback_doc    TEXT,                       -- 需要替换占位符的文档路径（相对仓库根）
    callback_tag    TEXT,                       -- [IMG_PENDING:id] 占位符
    callback_media_path TEXT,                  -- 生图完成后回填覆盖的二进制文件（仓库相对路径）
    status          TEXT DEFAULT 'pending',     -- pending / processing / done / failed / ascii_fallback
    lightai_task_id TEXT,                       -- LightAI 异步任务 ID
    result_url      TEXT,                       -- 生成图片的 URL（临时）
    result_path     TEXT,                       -- 下载后本地路径（相对资产库根）
    error_msg       TEXT,
    session_id      TEXT,                       -- 会话生图回挂 session_materials
    message_id      TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_image_requests_status ON image_requests(status);
CREATE INDEX IF NOT EXISTS idx_image_requests_project ON image_requests(project_id);

CREATE TABLE IF NOT EXISTS project_skills (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    skill_id     TEXT NOT NULL,        -- "unreal-cpp-dev" 或自定义 ID
    source       TEXT DEFAULT 'global', -- 'global' | 'custom'
    enabled      INTEGER DEFAULT 1,
    custom_name  TEXT,                 -- 自定义 Skill 显示名
    custom_path  TEXT,                 -- 自定义 Skill 文件路径（相对 data/project_skills/）
    created_at   TEXT NOT NULL,
    UNIQUE(project_id, skill_id)
);
CREATE INDEX IF NOT EXISTS idx_project_skills_project ON project_skills(project_id);

CREATE TABLE IF NOT EXISTS global_skill_settings (
    skill_id    TEXT PRIMARY KEY,
    enabled     INTEGER DEFAULT 1,   -- 1=开启, 0=关闭（覆盖 skills.json 默认值）
    updated_at  TEXT NOT NULL
);

-- ============================================================
-- ConfigPack 安装记录（每个项目装了哪些 Pack）
-- ============================================================
CREATE TABLE IF NOT EXISTS project_packs (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    pack_name    TEXT NOT NULL,
    installed_at TEXT NOT NULL,
    targets      TEXT DEFAULT '[]'   -- JSON: ["claude", "codebuddy"]
);
CREATE INDEX IF NOT EXISTS idx_project_packs_project ON project_packs(project_id);

-- ============================================================
-- ConfigPack 用户级安装记录（装到 ~/.{cli}/，本机所有项目/CLI 通用）
-- 与 project_packs 分离：无 project_id，重装按 pack_name upsert。
-- ============================================================
CREATE TABLE IF NOT EXISTS user_packs (
    id           TEXT PRIMARY KEY,
    pack_name    TEXT NOT NULL UNIQUE,
    installed_at TEXT NOT NULL,
    targets      TEXT DEFAULT '[]',  -- JSON: ["claude", "codebuddy", "cursor", "workbuddy"]
    install_root TEXT DEFAULT ''     -- 安装时的用户主目录，便于排查/迁移
);

-- ============================================================
-- 系统全局设置（key-value）
-- ============================================================
CREATE TABLE IF NOT EXISTS system_settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- ============================================================
-- Agent 级 LLM 配置（per-agent 覆盖，未配置即继承全局 .env）
-- ============================================================
CREATE TABLE IF NOT EXISTS agent_llm_config (
    id           TEXT PRIMARY KEY,
    agent_type   TEXT NOT NULL UNIQUE,      -- 具体 agent 名（如 ChatAssistant / DevAgent）
    api_format   TEXT,                      -- anthropic / openai / cli
    base_url     TEXT,
    api_key      TEXT,
    model        TEXT,
    cli_type     TEXT,
    cli_cmd      TEXT,
    cli_model    TEXT,
    cli_timeout  INTEGER,
    updated_at   TEXT NOT NULL
);

-- ============================================================
-- 工具调用审计日志（Phase 1 Hooks）
-- ============================================================
CREATE TABLE IF NOT EXISTS tool_audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tool_name   TEXT NOT NULL,
    project_id  TEXT,
    ticket_id   TEXT,
    agent_type  TEXT,
    duration_ms REAL,
    success     INTEGER NOT NULL DEFAULT 1,   -- 1=成功, 0=失败
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tool_audit_log_tool    ON tool_audit_log(tool_name);
CREATE INDEX IF NOT EXISTS idx_tool_audit_log_project ON tool_audit_log(project_id);
CREATE INDEX IF NOT EXISTS idx_tool_audit_log_ticket  ON tool_audit_log(ticket_id);
CREATE INDEX IF NOT EXISTS idx_tool_audit_log_created ON tool_audit_log(created_at);

-- ============================================================
-- CLI 后台任务日志（持久化，刷新后可恢复）
-- ============================================================
CREATE TABLE IF NOT EXISTS cli_task_log (
    id          TEXT PRIMARY KEY,          -- task_id
    project_id  TEXT,
    title       TEXT NOT NULL,
    tool        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'running',  -- running / success / error
    output      TEXT,                      -- 最终输出（最多 500 行）
    duration_ms INTEGER DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cli_task_log_project ON cli_task_log(project_id);
CREATE INDEX IF NOT EXISTS idx_cli_task_log_created ON cli_task_log(created_at DESC);

-- ============================================================
-- 工单命令执行记录（真 argv / cwd / exit_code / 输出）
--
-- 与三张邻表的分工（别再往它们身上堆）：
--   ticket_commands  — 历史遗产，command 列存的是中文散文（「写入文件: x.js」），
--                      result 恒 NULL。只读，仅供旧工单回填。
--   tool_audit_log   — 计数器：谁调了什么工具、多久、成没成。output_summary 只 200 字符。
--   cli_task_log     — 「一次聊天里的后台任务」，session_key 是 msg_group_key，
--                      没有 ticket_id。聊天视图继续用它。
-- 本表只管一件事：**工单执行期真实跑过的一条命令，能重放出当时的控制台**。
--
-- ⚠️ 建表和索引必须都在 SCHEMA_SQL 里一次给全，不要把列挪去 _auto_migrate：
--    init_tables 先 executescript(SCHEMA_SQL) 再迁移，而 executescript
--    **一条语句失败会整段中止**（索引引用尚不存在的列 → 该语句之后的表全建不出来）。
-- ============================================================
CREATE TABLE IF NOT EXISTS ticket_command_log (
    id             TEXT PRIMARY KEY,          -- TCMD-YYYYMMDD-xxxxxx
    ticket_id      TEXT,
    requirement_id TEXT,
    project_id     TEXT,
    log_id         TEXT,                      -- ticket_logs.id 反向指针（写入侧配对）
    source         TEXT NOT NULL,             -- git / cli_tool / shell / action
    tool           TEXT NOT NULL,             -- openspec_validate / git:push / shell / <action>
    agent_type     TEXT,
    command        TEXT NOT NULL,             -- 真 argv
    cwd            TEXT,
    exit_code      INTEGER,                   -- NULL = 没有退出码概念（Action）
    status         TEXT NOT NULL DEFAULT 'success',  -- success / error / timeout
    duration_ms    INTEGER,
    output         TEXT,                      -- 截断后内容（ANSI 已剥）
    output_bytes   INTEGER DEFAULT 0,         -- 截断前原始大小
    output_file    TEXT,                      -- 超大输出溢出落盘路径（预留）
    truncated      INTEGER NOT NULL DEFAULT 0,
    noise          INTEGER NOT NULL DEFAULT 0,  -- 1 = 例行 plumbing，列表默认不显示
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tcl_ticket  ON ticket_command_log(ticket_id, created_at);
CREATE INDEX IF NOT EXISTS idx_tcl_log     ON ticket_command_log(log_id);
CREATE INDEX IF NOT EXISTS idx_tcl_project ON ticket_command_log(project_id, created_at DESC);


CREATE TABLE IF NOT EXISTS permission_requests (
    id                TEXT PRIMARY KEY,
    tool_name         TEXT NOT NULL,
    tool_input_json   TEXT,
    risk_label        TEXT NOT NULL,        -- 展示给用户的风险说明
    project_id        TEXT,
    ticket_id         TEXT,
    agent_type        TEXT,
    status            TEXT NOT NULL DEFAULT 'pending',   -- pending / approved / denied / timeout
    created_at        TEXT NOT NULL,
    resolved_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_perm_req_status    ON permission_requests(status);
CREATE INDEX IF NOT EXISTS idx_perm_req_project   ON permission_requests(project_id);
CREATE INDEX IF NOT EXISTS idx_perm_req_created   ON permission_requests(created_at);

-- ============================================================
-- 三层融合：工单阶段状态表
-- ============================================================
CREATE TABLE IF NOT EXISTS ticket_phase_status (
    ticket_id         TEXT NOT NULL REFERENCES tickets(id),
    phase             TEXT NOT NULL,   -- propose/architecture/development/testing/verify/review/deploy
    status            TEXT NOT NULL DEFAULT 'pending',  -- pending/running/done/failed/skipped
    reset_count       INTEGER NOT NULL DEFAULT 0,
    last_reset_reason TEXT,
    last_reset_at     TEXT,
    completed_at      TEXT,
    PRIMARY KEY (ticket_id, phase)
);
CREATE INDEX IF NOT EXISTS idx_ticket_phase_ticket ON ticket_phase_status(ticket_id);

-- ============================================================
-- 三层融合：Specs 版本历史表
-- ============================================================
CREATE TABLE IF NOT EXISTS ticket_spec_versions (
    id             TEXT PRIMARY KEY,
    ticket_id      TEXT NOT NULL REFERENCES tickets(id),
    version        INTEGER NOT NULL DEFAULT 1,
    content        TEXT,              -- specs.md 快照
    change_summary TEXT,
    triggered_by   TEXT,             -- comment_id
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_spec_versions_ticket ON ticket_spec_versions(ticket_id);

-- ============================================================
-- 工单 Checkpoint（写前快照，对标 Cursor）
-- ============================================================
CREATE TABLE IF NOT EXISTS checkpoints (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL,
    ticket_id       TEXT NOT NULL,
    trigger         TEXT NOT NULL,
    parent_id       TEXT,
    agent_type      TEXT,
    action          TEXT,
    note            TEXT,
    created_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS checkpoint_files (
    id              TEXT PRIMARY KEY,
    checkpoint_id   TEXT NOT NULL REFERENCES checkpoints(id),
    path            TEXT NOT NULL,
    kind            TEXT NOT NULL,
    before_hash     TEXT,
    byte_size       INTEGER,
    skipped_reason  TEXT,
    UNIQUE(checkpoint_id, path)
);
CREATE INDEX IF NOT EXISTS idx_cp_ticket ON checkpoints(ticket_id, created_at);
CREATE INDEX IF NOT EXISTS idx_cpf_cp ON checkpoint_files(checkpoint_id);

-- ============================================================
-- 会话临时素材（探索期中间文件，不进 ArtifactStore / art_assets）
-- 方案：docs/20261101_01_会话临时素材管理方案.md
-- ============================================================
CREATE TABLE IF NOT EXISTS session_materials (
    id             TEXT PRIMARY KEY,
    session_id     TEXT NOT NULL,
    project_id     TEXT,
    message_id     TEXT,
    name           TEXT NOT NULL,
    mime           TEXT NOT NULL DEFAULT '',
    size_bytes     INTEGER NOT NULL DEFAULT 0,
    rel_path       TEXT NOT NULL,
    public_url     TEXT,
    origin         TEXT NOT NULL DEFAULT 'upload',
    status         TEXT NOT NULL DEFAULT 'scratch',
    expires_at     TEXT,
    promoted_sink  TEXT,
    promoted_id    TEXT,
    metadata       TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sm_session ON session_materials(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_sm_project ON session_materials(project_id, status);
CREATE INDEX IF NOT EXISTS idx_sm_status  ON session_materials(status, expires_at);

-- AI 生成任务统一记录（生图 / 生视频；供顶栏「AI 任务」指标统计）。
-- 全新增表，一次写全字段；老库 CREATE TABLE IF NOT EXISTS 会正常建出，无需 _auto_migrate。
CREATE TABLE IF NOT EXISTS ai_gen_tasks (
    id               TEXT PRIMARY KEY,           -- AIGEN-YYYYMMDD-xxxxxx
    kind             TEXT NOT NULL,              -- image / video
    provider         TEXT NOT NULL,              -- lightai / minimax_h3 / vc_sandbox / libtv / dreamina
    engine           TEXT DEFAULT '',           -- gemini / kling / jimeng / seedance2.0fast ...
    status           TEXT NOT NULL DEFAULT 'waiting',  -- waiting / running / done / failed
    prompt           TEXT,
    project_id       TEXT,
    ticket_id        TEXT,
    session_id       TEXT,
    message_id       TEXT,
    source           TEXT,                      -- 入口：image_requests / gen_image / cloud_video / vc_media / director
    external_task_id TEXT,                      -- 上游 task_id
    result_url       TEXT,
    result_path      TEXT,
    error            TEXT,
    queued_at        TEXT,
    started_at       TEXT,
    finished_at      TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_aigen_status  ON ai_gen_tasks(status);
CREATE INDEX IF NOT EXISTS idx_aigen_kind    ON ai_gen_tasks(kind);
CREATE INDEX IF NOT EXISTS idx_aigen_created ON ai_gen_tasks(created_at DESC);
"""


# 全局数据库实例
db = Database()
