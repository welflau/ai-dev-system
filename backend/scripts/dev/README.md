# 后端手动开发脚本

这些脚本从 `backend/` 根目录迁来。有的读取本机项目，有的会写数据库、启动 UE 或调用外部模型。请按具体用途单独运行。CI 只收集 `backend/tests/`。

从仓库根进入 `backend`，用 Python 模块名启动。这样业务导入能找到后端，原先相对工作目录的输入、输出位置也不变。例如下面的聊天动作状态检查自行创建并关闭临时数据库：

```sh
cd backend
python -m scripts.dev._test_v019_action_state
```

旧记录里的 `python _名字.py` 对应 `python -m scripts.dev._名字`。两项手动诊断也按此规则运行：`scripts.dev.test_import` 和 `scripts.dev.test_port`。三项 `_dump_*` 导出仍将供 JS 检查读取的 JSON 写在 `backend/`，不写到本目录。

已升级成自动化的用例见 [Harness 与审批](../../tests/harness/)、[Action](../../tests/actions/)、[评审](../../tests/agents/test_blind_review.py)、[会话日志](../../tests/test_session_logger.py)和[交付文件净化](../../tests/test_content_sanitizer.py)。这些用例用 `python -m pytest` 运行。

需求状态诊断也在此目录。`python -m scripts.dev.check_requirements` 会读取当前配置的业务库并列出活动需求；不作为测试运行。
