# ADS 开发路线图

## 当前开发状态（2026-11-30）

这是 ADS 产品的开发计划。阶段一至八保留当时的交付记录；其中的版本号、文件位置和测试数量仅代表当时。阶段九、十按当前工作区重新核对：**已实现**指所列范围有代码入口；**已验收**附本地验收记录；**待验收**指还缺满足原目标的证据。部分能力已在特定项目类型实现，不能据此宣布整个阶段完成。

| 近期交付 | 可核对的结果 |
| --- | --- |
| 项目画布：首版已在 8000 工作台验收 | 共用项目总览、需求、工单和阶段范围；可查看游戏预览、漫剧图片与视频，从节点和工单面板双向定位。回收站只读回查。后续：不可变资产版本、跨单来源与个人布局。[设计与实拍](docs/design/production-canvas/README.md) · [DevLog](dev-notes/2026-11-28_05_项目画布首版.md) |
| 项目 Git 策略：已完成本地验收 | 接入已有仓库默认自行管理，新建空项目默认本地提交。只有选择需求分支流程才自动建分支、合并；自动提交只含本次产物。手动和本地提交模式都可检查当前工作区。[方案与验收记录](docs/20261127_02_项目Git策略与构建解耦方案.md) · [真实仓库用例](backend/tests/test_project_git_policy.py) |
| 项目库改版：已在本机 Windows 工作台验收 | 黑色卡片按可用空间排 1–4 列；支持搜索、筛选和排序。首次加载失败不报 0，刷新失败保留列表，30 秒超时可重试。8000 工作台实读 19 个项目，5 项项目库浏览器用例通过。[方案及尺寸记录](docs/design/project-library/README.md) · [用例](scripts/frontend/smoke/workspace.spec.mjs) |
| AI 助手切换项目：已做浏览器回归 | 进入项目和返回全局分别加载各自的聊天；旧请求晚到也不能覆盖新会话。[上下文切换](frontend/js/navigation.js) · [工作台回归](scripts/frontend/smoke/workspace.spec.mjs) |
| R0–R6 重构：已完成报告列出的本地验收 | R192 在两个 Python 版本上各通过 2547 项后端测试；R193 另验 CLI 续聊和预算耗尽。不是对最新工作区重跑全量，也不代表远端 CI 或生产模型已验收。[验收报告与边界](docs/20261127_01_代码重构_本地验收与待评审事项.md) |
| 工单与插件：已有后续交付 | 工单可按项目特征组合阶段，Skill 的产物可交给下一阶段；H5 和 UE 有不同的检查、试玩和验收路径。[阶段组装](backend/sop/workflow_composer.py) · [工单链路用例](backend/tests/e2e/test_demo_chain.py) · [插件目录](backend/plugins/) |

## 阶段九：沙箱执行与真实验证（部分实现）

| 原计划 | 现有实现 | 剩余工作 / 验收条件 |
| --- | --- | --- |
| 9.1 项目沙箱 | Python、Node.js 和引擎工具已有带超时的本机执行路径；部署流程也能生成 Docker 配置。[TestAgent](backend/agents/test.py) · [CI 执行器](backend/ci_pipeline.py) | 尚未核实平台为每个项目创建和回收 Docker 容器，或在其中限制网络、内存和 CPU。Python / Node.js / Go 在隔离环境中的执行与清理仍待验收。 |
| 9.2 提交后构建和返工 | 后台 CI 默认关闭。设置 `ADS_CI_SCHEDULER_ENABLED=1` 并重启后，才巡检采用需求分支流程的项目；手动构建和工单自身的测试独立运行。自行管理和本地提交项目可直接构建当前工作区。匹配的 H5 工单在开发后安装缺失依赖、运行 tsc，类型检查失败会回开发阶段；试玩环节执行 Vite 构建。UE 编译失败可记录错误并建缺陷。[CI 调度](backend/ci_pipeline.py) · [H5 返工规则](backend/sop/fragments/h5_typecheck.yaml) · [类型检查](backend/plugins/h5/actions/h5_typecheck.py) · [UE 构建回归](backend/tests/harness/test_ci_build_lifecycle.py) | 通用 Python 项目的依赖安装和真实 import、任意前端的构建命令，以及构建失败日志回到原开发工单的完整链路，仍待验收。 |
| 9.3 产品验收 | 网页验收可启动本地服务、用 Playwright 截图，按模型能力使用截图或代码证据；插件可补充领域证据。H5 试玩还会检查浏览器运行错误。[产品验收](backend/actions/acceptance_review.py) · [H5 试玩](backend/plugins/h5/actions/h5_playtest.py) | 静态页面截图不覆盖后端 API，也不等同于与基准图做差异比较。通用沙箱内的业务接口断言、报告中的请求与响应证据、基准图对比仍待验收。 |
| 9.4 测试执行 | TestAgent 可生成测试文件、调用 `python -m pytest` 并解析输出；网页路径会启动 HTTP 服务、检查状态码和内容；UE 可调用 Automation 并输出带编译与试玩结果的报告。[执行与报告](backend/agents/test.py) | 这些路径未证明在项目沙箱中执行。ADS 自身的[覆盖率报告](scripts/coverage_report.py)不等于被测项目的覆盖率。另有明确缺口：内置 CI 的 `_run_tests` 在无用例或某些执行异常时返回成功并注明“跳过”，还不能保证构建通过就代表测试通过。 |
| 9.5 返工上限与人工处理 | 当前实现对累计 5 次打回、连续 3 次同因失败设限，也支持各阶段独立上限；达到条件进入 `blocked`，可人工解除。实际状态名不是旧计划拟定的 `needs_human_review`。[派单检查](backend/orchestration/ticket_pipeline.py) · [计数与重置](backend/orchestration/failure_counters.py) | 已有次数限制和人工入口，不需重做。每种返工路径是否都传递上一轮完整命令、日志和产物，仍待逐类验收。 |
| 9.6 执行过程可见 | 工单时间轴可查命令与阶段，UE 构建可推送逐行日志，工单动作可查看耗时与静默状态。[工单时间轴](backend/services/ticket_timeline.py) · [动作进度](backend/services/ticket_progress.py) · [日志回归](backend/tests/harness/test_ci_build_lifecycle.py) | 尚未核实通用沙箱会实时转发 stdout 和 stderr，也未证明所有构建和测试都有可量化的进度条。 |

## 阶段十：进阶功能（部分实现）

| 原计划 | 现有实现 | 剩余工作 / 验收条件 |
| --- | --- | --- |
| 10.1 多模型 | 已支持按 Agent 配置模型及恢复继承；并发会话可使用不同模型。另有会话费用和 Agent 耗时统计。[配置回归](backend/tests/api/test_agent_llm_config_routes.py) · [并发注入回归](backend/tests/test_model_injection.py) · [费用统计](backend/repositories/model_usage.py) | 同一任务、同一评分标准下的模型成本 / 质量 / 速度对比，尚缺验收。 |
| 10.2 项目模板 | 已有 [Web 脚手架](backend/actions/scaffold_web.py)、[H5 项目模板](backend/plugins/h5/actions/instantiate_h5_template.py)及 [UE 模板实例化回归](backend/tests/plugins/test_template_copy_report.py)。 | Web API、全栈、CLI 通用模板及用户自建模板的创建和复用流程，尚缺验收。 |
| 10.3 实时协作 | 全局、项目、工单有 [SSE 订阅](backend/api/event_streams.py)；[Agent 群聊](backend/tests/api/test_chat_group_replies.py)已有回归。 | 尚未核实面向多位真实用户的 WebSocket 双向协作、身份归属与并发编辑；不能用 SSE 或 Agent 群聊代替验收。 |
| 10.4 历史分析与学习 | 已有[工单工时及返工统计](backend/services/efficiency.py)、[跨工单失败案例](backend/failure_library.py)和[成功工单提取 Skill 草案](backend/actions/skill_extractor.py)。 | 自动调整提示词并以对照任务验证质量是否提升，尚缺验收。 |
| 10.5 外部 CI/CD | ADS 仓库本身使用 [GitHub Actions](.github/workflows/ci.yml)；产品内置 CI 能触发构建并记录结果。[内置 CI](backend/ci_pipeline.py) · [部署入口](backend/agents/deploy.py) | 内置部署入口报告任务已启动，构建终态另行通知。用户项目对接 GitHub Actions / GitLab CI、自动触发远端流水线并把最终部署结果回写原工单，仍待验收。 |

**建议下一项：** 先补齐 9.4 的构建结果判定，用“用例通过 / 用例失败 / 无用例 / 执行器异常”四种输入验证页面和工单能区分结果；再以一个示例项目验收 9.1 的容器隔离与回收。后续勾选计划时，同时记录适用的项目类型、代码入口和验收结果。

## 历史里程碑：阶段一至八

以下保留早期各版本交付时的记录。

## 阶段一: 基础框架搭建 (MVP) ✅

### 1.1 后端基础架构 ✅
- [x] 创建项目目录结构
- [x] 配置Python依赖(requirements.txt, requirements-mvp.txt)
- [x] 实现基础数据模型(schemas.py, enums.py)
- [x] 实现工具注册表(registry.py)
- [x] 实现文件操作工具(file_tool.py)
- [x] 实现Git操作工具(git_tool.py)
- [x] 实现Agent基类(base.py)
- [x] 实现ProductAgent(product.py)
- [x] 创建FastAPI主应用(main.py)
- [x] 添加测试用例(test_tools.py)

### 1.2 前端基础架构 ✅
- [x] 创建前端项目(纯 HTML/CSS/JavaScript)
- [x] 实现基础布局组件(侧边栏、主内容区)
- [x] 实现需求提交页面
- [x] 实现项目看板页面
- [x] 实现工具列表页面
- [x] 集成后端 API

### 1.3 核心模块实现 ✅
- [x] Task Decomposer (任务分解器) - 基于关键词匹配的规则引擎
- [x] State Manager (状态管理器) - 内存版项目/任务状态管理
- [x] Orchestrator (协调器) - 串联分解、状态管理、任务执行
- [x] 前端升级 - 项目详情页、阶段进度条、任务列表展示
- [x] 协调器单元测试 (test_orchestrator.py) - 21个测试用例
- [x] 后端 API 升级至 v0.2.0 - 完整的项目管理接口

### 1.4 Agent实现(基础版) ✅
- [x] ProductAgent - 需求分析（框架已实现，需接入LLM）
- [x] DevAgent - 代码生成（基于模板引擎，14 种任务处理器）
- [x] ArchitectAgent - 架构设计（基于模板引擎，7 种设计方案）
- [x] Orchestrator 集成 Agent 执行（execute_task / execute_next_task）

### 1.5 工具集成 ✅
- [x] Git工具 (init, add, commit, push, create_branch)
- [x] 文件读写工具 (writer, reader, directory_lister)

### 1.6 测试和文档 ✅
- [x] 工具单元测试 (8个用例)
- [x] 协调器单元测试 (21个用例)
- [x] Agent 单元测试 (17个用例: DevAgent 10 + ArchitectAgent 7)
- [x] 集成测试 (5个用例: Orchestrator + Agent 端到端)
- [x] API文档 (FastAPI自动生成)
- [x] 开发文档 (DEVELOPMENT.md)

---

## 阶段二: SQLite 持久化 + 体验升级 (v0.3.0) ✅

### 2.1 SQLite 持久化 ✅
- [x] DbStateManager - SQLite 数据库替代内存存储
- [x] 项目/任务/日志数据重启后不丢失
- [x] 与内存版 StateManager 相同接口，无缝切换
- [x] 17 个专属测试全部通过

### 2.2 执行体验升级 ✅
- [x] 一键全量执行 (/api/projects/{id}/execute-all)
- [x] 自动依次执行所有 pending 任务直到完成
- [x] 前端增加 ⚡ 一键全量执行按钮

### 2.3 项目文件管理 ✅
- [x] 项目文件浏览器 (API: 列出文件树 + 读取文件内容)
- [x] 代码预览（深色主题）
- [x] 路径安全检查（防目录穿越）

### 2.4 前端体验优化 ✅
- [x] 版本升级到 v0.3.0
- [x] 使用指引页面（快速上手 + FAQ + API 一览）

---

## 阶段三: LLM 智能引擎 (v0.4.0) ✅

### 3.1 LLM 客户端层 ✅
- [x] LLMClient 类 (backend/llm/client.py)
- [x] 同步: generate(), chat(), chat_with_tools(), stream()
- [x] 异步: agenerate(), achat(), astream()
- [x] OpenAI 兼容 API 格式（支持 CodeBuddy/DeepSeek/Moonshot 等）
- [x] 自动降级: LLM 不可用时返回 [LLM_UNAVAILABLE]

### 3.2 集中化配置管理 ✅
- [x] Settings 类 (backend/config.py)
- [x] 环境变量: LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
- [x] .env 文件支持（.gitignore 已忽略）

### 3.3 智能任务分解 ✅
- [x] LLM 模式: 自然语言需求 → JSON 任务列表
- [x] 规则引擎降级方案（原关键词匹配逻辑保留）

### 3.4 智能架构设计 ✅
- [x] 每个设计方法支持 LLM 生成 + 模板降级双模式

### 3.5 智能代码生成 ✅
- [x] 无匹配 handler 时自动尝试 LLM 生成多文件代码

### 3.6 前端 LLM 配置面板 ✅
- [x] API 端点: GET /api/llm/status, POST /api/llm/test, POST /api/llm/config
- [x] 前端配置页面 + 连接测试

---

## 阶段四: Agent 协作 + 实时推送 (v0.5.0) ✅

### 4.1 Agent 间上下文传递 ✅
- [x] Orchestrator 维护 _project_context 缓存
- [x] ArchitectAgent 输出 → DevAgent 上下文（设计文档驱动代码生成）
- [x] DevAgent 输出 → TestAgent 上下文（已有代码驱动测试生成）
- [x] 自动收集已生成文件列表（避免重复生成）

### 4.2 TestAgent 实现 ✅
- [x] LLM 模式：根据已有代码智能生成 pytest 测试
- [x] 模板降级：conftest.py + 模块测试 + pytest.ini
- [x] 读取项目代码文件供 LLM 参考

### 4.3 ProductAgent 接入 ✅
- [x] ProductAgentAdapter 同步适配器（桥接原 async 接口）
- [x] LLM 模式：智能需求分析 + PRD 生成
- [x] 模板降级：关键词提取 + 基础 PRD 文档

### 4.4 DevAgent 增强 ✅
- [x] _llm_generate_code 注入架构设计上下文
- [x] 注入已有文件列表（避免重复生成）

### 4.5 SSE 实时推送 ✅
- [x] EventBus 事件总线（支持多客户端订阅）
- [x] /api/projects/{id}/events SSE 端点
- [x] 前端 EventSource 订阅（替代 8 秒轮询）
- [x] 心跳保活 + 自动重连
- [x] Toast 通知系统

### 4.6 代码语法高亮 ✅
- [x] highlight.js 集成（CDN 加载）
- [x] 自动语言检测（Python/JS/HTML/CSS/JSON 等）
- [x] 文件类型标签显示

---

## 阶段五: 质量 + 部署 (v0.6.0) ✅

### 5.1 ReviewAgent 实现 ✅
- [x] 代码审查 Agent（代码规范检查、安全漏洞扫描）
- [x] LLM + 规则引擎双模式
- [x] 10 种审查规则（SEC-001~003、PY-001~005、STYLE-001、DOC-001）
- [x] Markdown 审查报告生成（评分 A~F）

### 5.2 DeployAgent 实现 ✅
- [x] 部署 Agent（Dockerfile + docker-compose 生成）
- [x] CI/CD 配置生成（GitHub Actions）
- [x] Nginx 反向代理配置（自动检测前端）
- [x] 部署文档自动生成
- [x] 项目结构智能分析（技术栈、数据库、前端检测）

### 5.3 项目打包下载 ✅
- [x] ZIP 打包项目文件
- [x] 一键下载按钮（前端）
- [x] API 端点 GET /api/projects/{id}/download

### 5.4 更多测试 ✅
- [x] TestAgent 单元测试（4 个）
- [x] ReviewAgent 单元测试（7 个）
- [x] DeployAgent 单元测试（7 个）
- [x] ProductAgentAdapter 单元测试（6 个）
- [x] 共计 92 个测试全部通过

---

## 阶段六: 工单管理系统 (v0.7.0) ✅

### 6.1 类 TAPD 工单管理系统 ✅
- [x] 从 Pipeline 模式升级为三级工单模型：需求单 → 任务单 → 子任务
- [x] 工单状态机（13 种工单状态 + 6 种需求状态）
- [x] Agent 接单/流转/日志追溯
- [x] 5 列看板视图（待办→进行中→待审查→待测试→已完成）

### 6.2 后端架构重写 ✅
- [x] 单文件模块架构（models.py, orchestrator.py, llm_client.py, database.py, events.py, utils.py）
- [x] 6 张数据表：projects, requirements, tickets, subtasks, ticket_logs, artifacts
- [x] 旧 v0.6.0 遗留文件全部清理（26 文件，6477 行删除）

### 6.3 前端 SPA 重写 ✅
- [x] 完整 SPA 前端（app.js ~600 行）：项目管理、需求提交、看板、工单详情抽屉
- [x] SSE 实时推送集成

---

## v0.7.1: LLM 会话日志 + 产出文件展示 ✅

- [x] 新增 llm_conversations 表（7 张表总计）
- [x] llm_client.py: chat() 自动记录会话（prompt/response/tokens/耗时）
- [x] set_llm_context() / clear_llm_context() 关联工单/需求
- [x] 新增 API: GET /tickets/{id}/llm-logs, /requirements/{id}/llm-logs, /tickets/{id}/artifacts, /requirements/{id}/artifacts
- [x] Pipeline Job 面板 3 个 Tab: 📋日志 / 🤖AI对话 / 📦产出文件
- [x] AI 对话 Tab: 展示完整 prompt/response + tokens/耗时/model/状态
- [x] 产出文件 Tab: 文件类型 icon/名称/文件列表展开
- [x] 工单详情抽屉: 产物增加文件列表 + 类型标签

---

## 阶段七: Git 仓库集成 (v0.8.0) ✅

### 7.1 Git 操作管理器 ✅
- [x] 新增 git_manager.py: 异步 Git 操作（init/write/commit/push/log/tree/diff）
- [x] 通过 asyncio.create_subprocess_exec 调用 git CLI（不依赖 GitPython）
- [x] 项目仓库路径: backend/projects/<project_id>/
- [x] 标准目录结构: src/api/, src/models/, src/services/, src/utils/, tests/, docs/, config/, build/

### 7.2 Agent 文件输出改造 ✅
- [x] 6 个 Agent 全部改造返回 files 字典：包含真实文件内容（代码/文档/配置）
- [x] Orchestrator 集成 GitManager：Agent 执行后自动写文件 + commit + push

### 7.3 命令记录 + 前端增强 ✅
- [x] 新增 ticket_commands 表（8 张表总计），记录每步执行命令
- [x] projects 表新增 git_repo_path / git_remote_url 字段
- [x] 创建项目时自动初始化 Git 仓库
- [x] 新增 10 个 API 端点：git/tree, git/log, git/file, git/diff, git/remote, commands
- [x] 前端 Job 抽屉新增第 4 个 Tab: ⚙️配置（执行命令列表，类蓝盾 CI 配置视图）
- [x] 前端侧栏新增 📂仓库文件浏览（文件树 + 文件内容查看 + Git 日志）

---

## 阶段八: AI 聊天面板 (v0.9.0) ✅

### 8.1 聊天面板 UI ✅
- [x] 右侧聊天面板（可折叠/展开，grid 三栏布局）
- [x] 模式切换栏（全局对话 / 工单对话）
- [x] 聊天消息支持简单 Markdown 格式化（代码块/行内代码/加粗）

### 8.2 全局对话模式 ✅
- [x] 用户与 AI 自由对话，LLM 带项目上下文（需求状态 + 工单概况）
- [x] 指令解析: AI 回复中提取 [ACTION:CREATE_REQUIREMENT] 自动创建需求

### 8.3 工单对话模式 ✅
- [x] 选中工单加载该工单的 AI 对话历史（来自 llm_conversations 表）
- [x] 工单抽屉新增 '💬 AI 对话' 按钮，联动聊天面板

### 8.4 后端支持 ✅
- [x] 新增 api/chat.py: 3 个端点（POST chat, GET history, GET ticket conversations）
- [x] 新增 chat_messages 表（9 张表总计）
