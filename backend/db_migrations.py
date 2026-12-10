"""SQLite 结构升级。迁移按顺序追加；不能修改已经发布的版本。"""
import logging

logger = logging.getLogger("database")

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

LEGACY_COLUMNS = (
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
    # 为什么在迁移中补列而不是只写 SCHEMA_SQL：老库的 artifacts 表已存在，
    # `CREATE TABLE IF NOT EXISTS` 对它是 no-op，新列不会被补上。两边都写才覆盖
    # 新库与老库。反过来，**不能给这几列建索引**（哪怕放在 SCHEMA_SQL 里）——
    # init_tables 是先 executescript 再迁移，老库跑到 `CREATE INDEX ... (kind)`
    # 时该列尚不存在，而 executescript 一条语句失败会整段中止，其后所有建表全废。
    # 见 database.SCHEMA_SQL 中 ticket_command_log 上方的说明。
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
)


async def migrate_blackboard_key(conn):
    """保留旧会话的原始 JSON 和版本；未知主键拒绝迁移。"""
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


async def migrate_v1(conn):
    await migrate_blackboard_key(conn)
    known_columns = {}
    for table, column, definition in LEGACY_COLUMNS:
        if table not in known_columns:
            async with conn.execute(f"PRAGMA table_info({table})") as cursor:
                known_columns[table] = {row[1] for row in await cursor.fetchall()}
        if column not in known_columns[table]:
            await conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            known_columns[table].add(column)
            logger.info("数据库迁移: 已添加列 %s.%s (%s)", table, column, definition)
    # 触发器依赖补列后的 active_run_id。
    await conn.execute("""
        CREATE TRIGGER IF NOT EXISTS tickets_invalidate_run_on_status_change
        AFTER UPDATE OF status ON tickets
        WHEN OLD.status IS NOT NEW.status AND NEW.active_run_id IS NOT NULL
             AND OLD.active_run_id IS NEW.active_run_id
        BEGIN
            UPDATE tickets SET active_run_id = NULL WHERE id = NEW.id;
        END
    """)


async def migrate_project_git_policy(conn):
    # Some v1 databases already have these nullable columns, others predate the policy.
    async with conn.execute("PRAGMA table_info(projects)") as cursor:
        existing = {row[1] for row in await cursor.fetchall()}
    for column, definition in (("git_workflow", "TEXT"), ("git_auto_push", "INTEGER")):
        if column not in existing:
            await conn.execute(f"ALTER TABLE projects ADD COLUMN {column} {definition}")


async def migrate_conversation_run(conn):
    async with conn.execute("PRAGMA table_info(llm_conversations)") as cursor:
        columns = {row[1] for row in await cursor.fetchall()}
    if "dispatch_run_id" not in columns:
        await conn.execute("ALTER TABLE llm_conversations ADD COLUMN dispatch_run_id TEXT")


async def migrate_chat_video(conn):
    """聊天即时生视频：确认卡点「生成」后入队，后台生成，完成后 SSE 推回聊天。"""
    await conn.execute("""
        CREATE TABLE IF NOT EXISTS video_requests (
            id               TEXT PRIMARY KEY,
            project_id       TEXT,
            provider         TEXT NOT NULL,
            prompt           TEXT NOT NULL,
            first_frame      TEXT,
            duration         REAL NOT NULL DEFAULT 5,
            aspect_ratio     TEXT NOT NULL,
            resolution       TEXT NOT NULL,
            status           TEXT NOT NULL DEFAULT 'waiting',
            result_url       TEXT,
            result_path      TEXT,
            error            TEXT,
            external_task_id TEXT,
            session_id       TEXT,
            message_id       TEXT,
            created_at       TEXT NOT NULL,
            updated_at       TEXT NOT NULL
        )
    """)
    await conn.execute("CREATE INDEX IF NOT EXISTS idx_vr_status ON video_requests(status)")


MIGRATIONS = (migrate_v1, migrate_project_git_policy, migrate_conversation_run, migrate_chat_video)


async def _schema_version(conn):
    async with conn.execute("PRAGMA user_version") as cursor:
        version = (await cursor.fetchone())[0]
    if not 0 <= version <= len(MIGRATIONS):
        raise RuntimeError(f"不支持的数据库版本 {version}；当前程序最高支持 {len(MIGRATIONS)}")
    return version


async def apply_schema(conn, initial_schema):
    """调用方持有 Database 的写锁；DDL、数据复制、触发器和版本号一起提交。"""
    if conn.in_transaction:
        raise RuntimeError("写连接已有未结束的事务")
    version = await _schema_version(conn)
    if version == len(MIGRATIONS):
        return

    try:
        if version == 0:
            # executescript 在已有事务中可能隐式提交。将 BEGIN 放进脚本本身，
            # 让空库建表和无版本旧库升级都留在同一个事务里。
            await conn.executescript("BEGIN IMMEDIATE;\n" + initial_schema)
        else:
            await conn.execute("BEGIN IMMEDIATE")
        # 此进程等写锁期间，另一个进程可能已完成升级。
        current = await _schema_version(conn)
        for index in range(current, len(MIGRATIONS)):
            await MIGRATIONS[index](conn)
            await conn.execute(f"PRAGMA user_version = {index + 1}")
        await conn.commit()
    except BaseException:
        await conn.rollback()
        raise
