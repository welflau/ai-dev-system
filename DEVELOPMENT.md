# 开发文档

## 项目概述

AI 自动开发系统是一个从自然语言需求到可运行软件的端到端自动化开发平台。用户提交需求描述后，系统自动完成需求分析、架构设计、代码生成、测试验证、代码审查和部署配置全流程。

**当前版本：v0.6.0**

## 技术栈

| 层级 | 技术 | 说明 |
|------|------|------|
| 后端框架 | FastAPI | Python 异步 Web 框架 |
| 前端 | HTML / CSS / JavaScript | 纯原生实现，无框架依赖 |
| 数据存储 | SQLite | DbStateManager 持久化 |
| LLM | OpenAI 兼容 API | 支持 CodeBuddy/DeepSeek/Moonshot 等 |
| 实时推送 | SSE (sse-starlette) | 替代轮询的实时事件流 |
| 代码高亮 | highlight.js | CDN 加载，自动语言检测 |
| 测试 | pytest | 92 个测试用例 |
| CI/CD | GitHub Actions | 自动运行 pytest + flake8 |

## 目录结构

```
ai-dev-system/
├── backend/                      # 后端代码
│   ├── agents/                   # AI Agent 实现
│   │   ├── __init__.py           # 导出全部 Agent
│   │   ├── base.py               # BaseAgent 抽象基类
│   │   ├── product.py            # 原始 ProductAgent (async, 通过 Adapter 使用)
│   │   ├── dev.py                # DevAgent (代码生成, 14 种任务 + LLM)
│   │   ├── architect.py          # ArchitectAgent (架构设计, 7 种方案 + LLM)
│   │   ├── test_agent.py         # TestAgent (测试生成, LLM + 模板)
│   │   ├── review_agent.py       # ReviewAgent (代码审查, 10 种规则 + LLM)
│   │   └── deploy_agent.py       # DeployAgent (部署配置, Docker/CI/Nginx)
│   ├── models/                   # 数据模型
│   │   ├── enums.py              # 枚举定义 (TaskStatus, AgentType, etc.)
│   │   └── schemas.py            # Pydantic 模型 (Task, Requirement, etc.)
│   ├── orchestrator/             # 协调器
│   │   ├── coordinator.py        # Orchestrator + ProductAgentAdapter
│   │   ├── decomposer.py         # TaskDecomposer (LLM + 规则引擎)
│   │   ├── state_manager.py      # StateManager 内存版
│   │   └── db_state_manager.py   # DbStateManager SQLite 版
│   ├── llm/                      # LLM 客户端
│   │   ├── __init__.py           # 导出 LLMClient
│   │   └── client.py             # LLMClient (OpenAI 兼容)
│   ├── tools/                    # 开发工具
│   │   ├── registry.py           # ToolRegistry 工具注册表
│   │   ├── file_tool.py          # 文件读写工具
│   │   └── git_tool.py           # Git 操作工具
│   ├── tests/                    # 测试
│   │   ├── test_tools.py         # 工具测试 (8)
│   │   ├── test_orchestrator.py  # 协调器测试 (21)
│   │   ├── test_agents.py        # Agent + 集成测试 (22+)
│   │   ├── test_agent.py         # Agent 模板生成测试
│   │   └── test_new_agents.py    # ReviewAgent + DeployAgent + ProductAdapter 测试 (24)
│   ├── projects/                 # Agent 生成的项目文件输出目录
│   ├── config.py                 # 集中化配置 (Settings)
│   ├── main.py                   # FastAPI 主应用入口
│   ├── .env.example              # 环境变量模板
│   └── requirements.txt          # Python 依赖
├── frontend/                     # 前端代码
│   ├── index.html                # 主页面 (含全部 CSS + HTML)
│   └── app.js                    # 应用逻辑 (路由/API/SSE/Pipeline看板/高亮)
├── .github/workflows/ci.yml      # CI 配置
├── ROADMAP.md                    # 开发路线图
└── DEVELOPMENT.md                # 本文档
```

## 快速开始

### 重构文档与 DevNote 的 HTML 副本

从[代码重构文档索引](docs/代码重构_文档索引.html)浏览项目体检、重构方案和按日期排列的开发笔记。可以直接用浏览器打开本地文件，无需启动后端。分享整套文档时保留 `docs/` 和 `dev-notes/` 的相对位置及各自的 `assets/` 目录。

新增或修改文档时，保留 Markdown 原稿，并在同一目录交付同名 HTML。重构系列的文件名统一含「代码重构」；导出器自动收集 `docs/` 和 `dev-notes/` 中含此关键词的 Markdown。其他需要同时交付的笔记可登记到 `scripts/docs-html/export.mjs` 的 `extra` 列表中。

在仓库根目录使用 Node.js 22 或更高版本，首次执行第一个命令。修改原稿后，运行生成和校验命令，再一起提交原稿、HTML、索引与图像：

```sh
npm --prefix scripts/docs-html ci --ignore-scripts
npm --prefix scripts/docs-html run build
npm --prefix scripts/docs-html run check
```

生成时在本地把 Mermaid 转为 SVG，并确认原稿中的截图可用。校验命令只读；副本缺失或内容过期时会列出文件并返回非零退出码。相关文档和工具推送到 `main`、`develop` 或提交到这两个分支的 PR 时，[文档工作流](.github/workflows/docs-html.yml)会运行同一项检查。

### 重构指标与覆盖率

重构前后可在 Git 工作副本根目录运行 `python scripts/code_metrics.py --check`。这项检查只使用 Python 标准库（3.11+），不启动应用。若指标改善，运行 `python scripts/code_metrics.py --write-baseline` 收紧上限；超出任一现有上限时，该命令会拒绝写入。

要复现 CI 的覆盖率报告，请使用已安装测试依赖（另需 `pytest-cov` 和 `coverage>=7.6`）、没有真实运行配置和业务数据的独立副本：

```sh
cd backend
python -m pytest --cov --cov-config=.coveragerc --cov-report=
cd ..
python scripts/coverage_report.py --output artifacts/backend-coverage.json
```

脚本输出自有后端及三个重构入口的语句覆盖率。GitHub Actions 将同一张表写到运行摘要，完整 JSON 放在 `backend-coverage` 构件中。覆盖率暂不设硬门槛。
### 环境要求

- Python 3.8+
- pip

### 安装依赖
```bash
cd backend
pip install -r requirements.txt
```

### 配置 LLM (可选)
```bash
cd backend
cp .env.example .env
# 编辑 .env 填入你的 API Key
```

### 启动后端
```bash
cd backend
python main.py
```

不要用 `uvicorn main:app --reload`：reload 模式在 Windows 下有路径污染问题，代码改动可能不生效（见 README「启动」一节）。服务默认只监听 `127.0.0.1`，需要对外时在 `backend/.env` 里设置 `HOST=0.0.0.0`。

### 访问系统
- 前端界面：http://127.0.0.1:8008/app
- API 文档：http://127.0.0.1:8008/docs
- 健康检查：http://127.0.0.1:8008/api/health

### 运行测试
```bash
cd backend
python -m pytest tests/ -v
```

## 核心架构

### 请求处理流程

```
用户需求 → FastAPI → Orchestrator → TaskDecomposer → DbStateManager
                                        ↓
                                    Agent 池 (上下文传递)
              ┌──────────┬──────────┬──────────┬──────────┬──────────┐
         ProductAgent  ArchitectAgent  DevAgent  TestAgent  ReviewAgent  DeployAgent
              ↓              ↓           ↓          ↓          ↓           ↓
           PRD 文档       设计文档     代码文件    测试文件    审查报告    部署配置
                                                                ↓
                                    SSE EventBus → 前端实时更新 (Pipeline 看板)
```

### Agent 间上下文传递

```
ProductAgent → 需求分析/PRD
                ↓ (design_outputs)
ArchitectAgent → 架构设计文档
                ↓ (design_outputs + existing_files)
DevAgent → 代码文件（参考架构设计，避免重复生成）
                ↓ (dev_outputs + existing_files)
TestAgent → 测试代码（参考已有代码生成针对性测试）
                ↓ (review_context)
ReviewAgent → 代码审查报告（10 种规则 + LLM 智能分析）
                ↓ (deploy_context)
DeployAgent → 部署配置（Dockerfile + docker-compose + CI/CD + Nginx）
```

### 1. Orchestrator (协调器)

`backend/orchestrator/coordinator.py`

核心调度中心，负责：
- `process_request()` - 接收需求，触发任务分解，创建项目
- `execute_task()` - 调用对应 Agent 执行指定任务（含上下文传递）
- `execute_next_task()` - 按阶段顺序执行下一个 pending 任务
- `_collect_completed_outputs()` - 收集已完成任务输出（供后续 Agent 使用）
- `_save_task_output()` - 保存 Agent 执行结果到上下文缓存

### 2. Agent 系统 (6 个已实现)

| Agent | 文件 | 功能 | LLM 模式 | 模板降级 |
|-------|------|------|----------|----------|
| ProductAgent | coordinator.py (Adapter) | 需求分析 + PRD 生成 | ✅ | ✅ |
| ArchitectAgent | agents/architect.py | 7 种架构设计方案 | ✅ | ✅ |
| DevAgent | agents/dev.py | 14 种代码生成任务 | ✅ | ✅ |
| TestAgent | agents/test_agent.py | pytest 测试生成 | ✅ | ✅ |
| ReviewAgent | agents/review_agent.py | 代码审查 (10 种规则 + 评分 A~F) | ✅ | ✅ |
| DeployAgent | agents/deploy_agent.py | Docker + CI/CD + Nginx 部署配置 | ✅ | ✅ |

所有 Agent 统一接口：`execute(task_name: str, context: dict) -> dict`

### 3. SSE 实时推送

`backend/main.py` - EventBus

- 前端通过 `EventSource` 订阅 `/api/projects/{id}/events`
- 事件类型：`init`, `task_update`, `task_progress`, `execute_all_done`, `heartbeat`
- 30 秒心跳保活，自动重连
- 完全替代原 8 秒轮询（降级为 30 秒轮询仅在不支持 EventSource 的浏览器）

### 4. LLM 客户端

`backend/llm/client.py`

- OpenAI 兼容 API 格式
- 同步: generate(), chat(), chat_with_tools(), stream()
- 异步: agenerate(), achat(), astream()
- 降级标记: `[LLM_UNAVAILABLE]`
- 配置: 环境变量或运行时更新

### 5. 工具系统

已注册工具 (8个)：
- FileWriterTool / FileReaderTool / DirectoryListerTool
- GitInitTool / GitAddTool / GitCommitTool / GitPushTool / GitCreateBranchTool

### 6. Pipeline 看板 (v0.6.0)

前端 Pipeline 看板视图：
- 横向 Stage 卡片（需求→架构→开发→测试→部署）+ 连接箭头
- 阶段状态可视化：completed(绿) / running(蓝脉冲) / failed(红) / pending(灰)
- 步骤点击打开日志抽屉（VS Code 风格暗色终端）
- task_logs 表 + started_at/completed_at/duration_seconds 时间追踪

## API 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | /api/health | 健康检查（返回 status 与版本号） |
| POST | /api/process | 提交需求，触发任务分解 |
| GET | /api/projects | 获取所有项目列表 |
| GET | /api/projects/{id}/state | 获取项目详情 + 任务列表 |
| POST | /api/projects/{id}/execute | 执行项目的下一个任务 |
| POST | /api/projects/{id}/execute-all | 一键全量执行所有任务 |
| GET | /api/projects/{id}/events | **SSE 实时推送**（替代轮询）|
| GET | /api/projects/{id}/files | 列出项目文件 |
| GET | /api/projects/{id}/files/{path} | 读取项目文件内容 |
| GET | /api/projects/{id}/download | 项目 ZIP 打包下载 |
| GET | /api/projects/{id}/tasks/{task_id}/logs | 查询任务执行日志 |
| PUT | /api/projects/{id}/tasks/{task_id} | 更新指定任务状态 |
| GET | /api/llm/status | LLM 配置状态 |
| POST | /api/llm/test | 测试 LLM 连接 |
| POST | /api/llm/config | 运行时更新 LLM 配置 |
| GET | /tools | 查看已注册的开发工具 |
| GET | /app | 前端主页面 |

完整接口文档访问：http://127.0.0.1:8008/docs

## 前端页面

| 页面 | 路由标识 | 功能 |
|------|---------|------|
| 首页 | home | 概览统计 + LLM 状态徽章 |
| 提交需求 | submit | 输入需求描述 + 技术栈 + 项目名 |
| 项目看板 | projects | 项目卡片列表，进度条 |
| 项目详情 | project-detail | Pipeline 看板、阶段分组任务列表、统计摘要、文件浏览、代码高亮预览、SSE 实时更新、日志抽屉 |
| 工具列表 | tools | 已注册开发工具 |
| LLM 配置 | llm-config | API 配置 + 连接测试 |
| 使用指引 | guide | 快速上手 + 功能说明 + FAQ |

## 测试

```bash
# 运行后端全量测试
cd backend && python -m pytest tests/ -v

# 运行特定测试
python -m pytest tests/harness/ -v               # 工具、预算、审批和子任务
python -m pytest tests/test_content_sanitizer.py  # 交付文件净化
python -m pytest tests/agents/ -v                 # Agent 与编排器
```

原来散在 `backend/` 根目录的手动脚本已归档。[运行说明](backend/scripts/dev/README.md)列出新命令及其工作目录。

新增数据库字段或表时，请同时维护 [新库结构](backend/database.py)和[有序迁移表](backend/db_migrations.py)。无版本库与空库从 0 升级；已经发布的迁移保持原样，下一次升级在 `MIGRATIONS` 末尾追加。迁移用传入的 SQLite 连接写入，不自行提交。需要每次启动检查的数据（如保留项目）放在版本迁移之外。

## 版本历史

| 版本 | 日期 | 主要功能 |
|------|------|---------|
| v0.1.0 | 2026-03-23 | 基础框架 + 工具系统 |
| v0.2.0 | 2026-03-23 | DevAgent + ArchitectAgent + 前端看板 |
| v0.3.0 | 2026-03-23 | SQLite 持久化 + 一键执行 + 文件浏览 |
| v0.4.0 | 2026-03-23 | LLM 智能引擎（任务分解 + 代码生成 + 架构设计）|
| v0.5.0 | 2026-03-23 | Agent 上下文传递 + TestAgent + ProductAgent + SSE + 语法高亮 |
| **v0.6.0** | 2026-03-23 | ReviewAgent + DeployAgent + Pipeline 看板 + ZIP 打包 + 日志面板 (92 个测试) |

## 扩展指南

### 添加新 Agent

1. 在 `backend/agents/` 创建新文件
2. 实现统一接口 `execute(task_name: str, context: dict) -> dict`
3. 在 `backend/agents/__init__.py` 导出
4. 在 `Orchestrator.__init__()` 的 `self.agents` 中注册
5. context 中可获取 `design_outputs`, `dev_outputs`, `test_outputs`, `existing_files`

### 添加新工具

1. 在 `backend/tools/` 创建新工具类
2. 实现 `execute(**params)` 和 `get_schema()` 方法
3. 在 `main.py` 中 `tool_registry.register()` 注册
