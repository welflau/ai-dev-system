CREATE TABLE projects (id TEXT PRIMARY KEY);
CREATE TABLE chat_messages (
    id TEXT PRIMARY KEY, project_id TEXT, session_id TEXT, role TEXT, content TEXT,
    created_at TEXT, images_json TEXT, thinking_json TEXT, action_type TEXT,
    action_data TEXT, action_state TEXT, action_result TEXT
);
INSERT INTO projects VALUES ('alpha'), ('beta'), ('empty'), ('bulk');
INSERT INTO chat_messages (id, project_id, session_id, role, content, created_at, action_data) VALUES
    ('m0','alpha','one','user','起草分镜','09:00',NULL),
    ('m2','alpha','two','assistant',' ','09:02','{"type":"document_generated","title":"分镜表","path":"board.md"}'),
    ('m1','alpha','one','assistant','','09:02','{"type":"document_generated","path":"outline.md"}'),
    ('m3','alpha','one','assistant',NULL,'09:03','{"message":"草案已归档。"}'),
    ('m4','alpha','two','user','','09:04','{"message":"不替换用户原文"}'),
    ('m5','alpha','two','assistant','','09:05','{}'),
    ('m6','alpha','two','assistant','保留这段文字。','09:06','{"message":"不替换已有正文"}'),
    ('b0','beta','one','user','另一份草稿','09:07',NULL);
UPDATE chat_messages SET images_json='["board.png"]', thinking_json='[{"round":1}]',
    action_state='executed', action_result='{"ok":true}' WHERE id='m2';
UPDATE chat_messages SET action_result='旧版纯文本', thinking_json='null' WHERE id='m3';
WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<54)
INSERT INTO chat_messages (id, project_id, session_id, role, content, created_at)
    SELECT printf('bulk-%02d',n),'bulk','one','user','历史样本','09:00' FROM seq;
