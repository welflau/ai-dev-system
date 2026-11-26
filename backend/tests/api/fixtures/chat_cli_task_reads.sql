-- 合成任务，无可执行命令。表仅保留查询用到的列。
CREATE TABLE cli_task_log (
    id TEXT PRIMARY KEY, project_id TEXT, title TEXT, tool TEXT, status TEXT,
    output TEXT, duration_ms INTEGER, created_at TEXT, updated_at TEXT,
    session_key TEXT, session_label TEXT
);
INSERT INTO cli_task_log VALUES
 ('draft','alpha','项目草稿','sample','running','历史进度',7,'10:02','10:02','scene','分镜'),
 ('notes','alpha','项目笔记','sample','running','一行'||char(10)||'二行',12,'10:01','10:01','notes','笔记'),
 ('memo','','全局备忘','sample','success','已归档',4,'10:03','10:03','scene','备忘');
