# install_local_skill：把本地目录装成 Skill

日期：2026-12-11 · 范围：Skill 安装工具（后端 + MCP + 提示词）

## 背景

上一轮修了「路径 + 这种skill 误弹建项目卡」的提示词后，用户要求把「本地目录装成 skill」做成一键工具。

## 改动

- `backend/skill_install.py`（L2 叶子）：`install_local_skill_impl(source_path, scope, name, overwrite)`——校验目录 + SKILL.md、解析 frontmatter（name/description）、名称白名单（`[A-Za-z0-9._-]+`）、拒绝源==目标，`scope=system` 拷到 `backend/skills/use_skills/`、`scope=codebuddy` 拷到 `~/.codebuddy/skills/`；系统级装完经 `runtime_facade.skills_reload()` 热重载。
- `runtime_facade.skills_reload()`：L0 门面动态取 `skills.skill_loader` 调 reload，避免 L2/L1 反向依赖 L3 的 skills。
- `actions/chat/install_local_skill.py`：聊天动作（API 模式），`scope` 参数枚举，`overwrite` 默认否，已存在时返回 `already_installed`。
- API：`POST /api/chat/install-local-skill`（全局路由）——MCP 工具经此转发，文件写在 backend 进程内，避免 MCP 子进程 cwd 不定。
- MCP：`ads_data_mcp_server.install_local_skill` 同名工具（CLI 模式）。
- 工具标签：`chat_tool_labels.py` / `tool-labels.js` 加「🧩 安装本地 Skill」。
- 提示词：`templates/chat/global.md` 的豁免清单改为「先读 SKILL.md → 调 install_local_skill」，并在「你的能力」加第 8 条。
- 分层：`skill_install` 归 L2（`layers.toml`）。

## 验证

- 新增 `tests/actions/test_install_local_skill.py`（8 项）：system 默认名 / codebuddy 作用域 + 自定义名 / 非法 scope 回退 / 缺 SKILL.md / 目录不存在 / 非法名称（`../`、`a/b`、空格、尖括号）/ 已安装与覆盖 / Action 包装 / MCP 工具已注册。
- 分层检查 0 违规；`tests/api` 聊天相关（image/video queue、mcp cards）回归通过。
- 临时端口实测端点：空路径、目录不存在分别返回正确错误。
- 没有用真实对话验证模型会调用。

## 说明

- 装到 `use_skills/` 后经 skill_loader 热重载，全局助手下一条消息可见；装到 `~/.codebuddy/skills/` 由 CodeBuddy CLI 原生发现。
- 安装只写到固定的两个目录，名称有白名单，不做其它文件操作。
