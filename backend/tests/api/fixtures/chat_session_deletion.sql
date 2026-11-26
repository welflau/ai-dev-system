-- 在生产建表、迁移完成的内存库中执行。两个 wrong 消息模拟历史归属不一致。
INSERT INTO projects (id, name, created_at, updated_at)
VALUES ('alpha','Alpha','2026-01-01','2026-01-01'), ('beta','Beta','2026-01-01','2026-01-01');
INSERT INTO chat_sessions (id, project_id, title, created_at, updated_at) VALUES
  ('a','alpha','项目讨论','2026-01-01','2026-01-01'),
  ('a-keep','alpha','保留的项目会话','2026-01-01','2026-01-01'),
  ('g',NULL,'全局讨论','2026-01-01','2026-01-01');
INSERT INTO chat_messages (id, project_id, session_id, role, content, created_at) VALUES
  ('ma','alpha','a','user','项目消息','2026-01-01'),
  ('ma2','alpha','a','assistant','项目回复','2026-01-01'),
  ('mg','__global__','g','user','全局消息','2026-01-01'),
  ('ma-keep','alpha','a-keep','user','同项目其他会话','2026-01-01'),
  ('wrong-a','beta','a','user','历史归属不一致','2026-01-01'),
  ('wrong-g','alpha','g','user','历史归属不一致','2026-01-01');
