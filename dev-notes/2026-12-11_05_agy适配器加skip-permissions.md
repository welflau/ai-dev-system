# agy 适配器加 --dangerously-skip-permissions

日期：2026-12-11 · 范围：agy CLI 适配器（纯一行参数）

## 现象

ChatAssistant 用 agy 时，让助手跑命令/写文件等需要权限的工具，agy 在 headless `--print` 模式下无法弹窗授权，自动拒绝，报「未授权」且无输出。

## 原因

`_CLI_ADAPTERS["agy"].build_cmd` 没像 claude/codebuddy/cursor 那样传权限跳过参数（它们分别是 `--dangerously-skip-permissions` / `--force` / `--trust`），agy 默认 `permission_mode=request-review`，headless 下工具调用全被拒。

## 改动

- `backend/llm/cli/adapters.py`：agy 的 `build_cmd` 补 `--dangerously-skip-permissions`，实测后 `permission_mode` 变 `always-proceed`，`run_command echo hi` 正常返回。

## 验证

- 直接调 agy 复现：无该参数 → auto-denied；加参数 → 工具正常执行。
- `test_cli_stream_replay.py`（含 agy resume/denied 用例）、`test_cli_models.py`、`test_api/test_model_command.py` 全绿（临时 DB_PATH）。

## 说明

- 后端需重启生效。
- 与其它 CLI 适配器安全姿态一致（都自动放行工具调用）；agy 仍是进程内工具，权限由 agy 自身 allow-rule 控制，此处是 ADS 层统一放行。
