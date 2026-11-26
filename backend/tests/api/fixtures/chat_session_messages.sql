CREATE TABLE chat_messages (
    id TEXT PRIMARY KEY, project_id TEXT, session_id TEXT, created_at TEXT,
    role TEXT DEFAULT 'assistant', content TEXT DEFAULT 'demo',
    images_json TEXT, thinking_json TEXT, action_type TEXT, action_state TEXT,
    action_data TEXT, action_result TEXT
);
CREATE TABLE tickets (id TEXT PRIMARY KEY, project_id TEXT, title TEXT, status TEXT, created_at TEXT);
INSERT INTO tickets VALUES
    ('old', 'alpha', '封面', 'done', '01'), ('chosen', 'alpha', '封面', 'pending', '02'),
    ('cancelled', 'alpha', '封面', 'cancelled', '03'), ('other', 'beta', '封面', 'done', '04'),
    ('global-match', '__global__', '封面', 'done', '05');
INSERT INTO chat_messages (id, project_id, session_id, created_at, action_type, action_state, action_data) VALUES
    ('a-2', 'alpha', 'shared', '01', 'confirm_direct_ticket', 'pending', '{"title":" 封面 "}'),
    ('a-1', 'alpha', 'shared', '01', NULL, NULL, NULL),
    ('a-3', 'alpha', 'shared', '02', 'confirm_direct_ticket', 'pending', '{"title":"未建"}'),
    ('a-4', 'alpha', 'shared', '03', 'confirm_direct_ticket', 'pending', 'not JSON'),
    ('elsewhere', 'alpha', 'elsewhere', '00', NULL, NULL, NULL),
    ('beta', 'beta', 'shared', '00', NULL, NULL, NULL),
    ('g-1', '__global__', 'shared', '02', 'confirm_direct_ticket', 'pending', '{"title":"封面"}'),
    ('g-0', '__global__', 'shared', '01', NULL, NULL, NULL);
UPDATE chat_messages SET images_json='["cover.png"]', thinking_json='["检查"]', action_result='{"ok":true}'
WHERE id IN ('a-1', 'g-0');
UPDATE chat_messages SET action_result='legacy text', thinking_json='null' WHERE id IN ('a-3','g-1');
