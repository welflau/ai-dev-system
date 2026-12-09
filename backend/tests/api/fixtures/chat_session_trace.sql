CREATE TABLE chat_sessions (id TEXT PRIMARY KEY, project_id TEXT, title TEXT);
CREATE TABLE projects (id TEXT PRIMARY KEY, git_repo_path TEXT);
CREATE TABLE ai_gen_tasks (
    id TEXT PRIMARY KEY, project_id TEXT, session_id TEXT, kind TEXT, provider TEXT, engine TEXT,
    status TEXT, created_at TEXT, prompt TEXT
);
CREATE TABLE chat_messages (
    id TEXT PRIMARY KEY, session_id TEXT, project_id TEXT, role TEXT DEFAULT 'user', content TEXT,
    action_type TEXT, action_data TEXT, thinking_json TEXT, turn_id TEXT,
    api_format TEXT, cli_type TEXT, llm_model TEXT, created_at TEXT
);
CREATE TABLE llm_conversations (
    id TEXT PRIMARY KEY, project_id TEXT, agent_type TEXT, action TEXT, model TEXT, input_tokens INTEGER,
    output_tokens INTEGER, duration_ms INTEGER, cost_usd REAL, status TEXT, tools_json TEXT,
    turn_id TEXT, started_at TEXT, created_at TEXT
);
CREATE TABLE tool_audit_log (
    id INTEGER PRIMARY KEY, project_id TEXT, tool_name TEXT, agent_type TEXT, duration_ms INTEGER,
    success INTEGER, input_summary TEXT, output_summary TEXT, error_msg TEXT, turn_id TEXT,
    started_at TEXT, created_at TEXT
);
INSERT INTO chat_sessions VALUES
    ('draft', 'alpha', '分镜讨论'), ('empty', 'alpha', ''), ('global', NULL, '日程'), ('g-empty', NULL, '');
INSERT INTO chat_messages (id, session_id, project_id, role, content, turn_id, created_at) VALUES
    ('old', 'draft', 'alpha', 'user', '早期备忘', NULL, '09:00'),
    ('msg-2', 'draft', 'alpha', 'assistant', '草案完成', 'art', '09:04'),
    ('msg-1', 'draft', 'alpha', 'user', '起草分镜', 'art', '09:04'),
    ('msg-3', 'draft', 'alpha', 'user', '确认安排', 'plan', '09:02'),
    ('global-msg', 'global', '__global__', 'user', '查阅日程', 'agenda', '09:05');
UPDATE chat_messages SET thinking_json='["核对镜头"]', action_data='{"ok":true}' WHERE id='msg-2';
UPDATE chat_messages SET thinking_json='legacy', action_data='legacy' WHERE id='old';
INSERT INTO llm_conversations (id,project_id,action,input_tokens,output_tokens,cost_usd,tools_json,turn_id,started_at,created_at)
VALUES ('compact','alpha','compact_history',120,12,0.0123456,'invalid','art','09:03','09:04'),
       ('main','alpha','chat_stream',30,8,0.0034567,'["outline"]','art',NULL,'09:02'),
       ('global-llm',NULL,'chat_stream',10,5,NULL,NULL,'agenda','09:05','09:06');
INSERT INTO tool_audit_log (id,project_id,tool_name,success,turn_id,started_at,created_at)
VALUES (1,'alpha','outline',1,'art','09:01','09:03'), (2,'alpha','query_engine:done',1,'art','09:04','09:05'),
       (3,NULL,'calendar',1,'agenda',NULL,'09:06');
