# 接入 Google Gemini（官方 OpenAI 兼容端点）

日期：2026-12-08 · 范围：LLM 接入、设置页

## 背景与选型

Google Gemini 有三种接法：

| 方式 | 端点 / 鉴权 | 结论 |
|---|---|---|
| Gemini Developer API（OpenAI 兼容） | `https://generativelanguage.googleapis.com/v1beta/openai`，`Authorization: Bearer <Gemini API Key>` | 采用。现有 `openai` 路径（`backend/llm/providers/openai.py`）直接可用，后端零改动 |
| Gemini 原生 API | `v1beta/models/{model}:generateContent`，`x-goog-api-key` | 不采用。要新增 Mixin 并改 `client.py` 三个分发点 |
| Vertex AI（OpenAI 兼容） | `.../endpoints/openapi/chat/completions`，GCP OAuth access token（约 1 小时过期） | 不采用。设置页只能存静态 key |

用户拍板：走兼容端点，连 Google 官方公网。端点和模型名来自官方文档（ai.google.dev/gemini-api/docs/openai、/models，2026-12-08 抓取），没有真实调用验证（手头没有 Gemini API Key）。

## 改动

- `frontend/index.html`：接入方式下拉新增「Google Gemini（官方 API Key）」（value=`google`）；模型输入框下方新增提示块 `llmGeminiHint`。
- `frontend/js/model-settings.js`：
  - 新增常量 `GEMINI_BASE_URL`（不带末尾斜杠，后端会拼 `/chat/completions`）和 `GEMINI_DEFAULT_MODEL`（`gemini-4-hydrogen`）。
  - 新增 `_llmPresetFormat(apiFormat, baseUrl)`：已保存的 `openai` + base_url 含 `generativelanguage.googleapis.com` 或 `tokenlink.woa.com` 时，回显为 `google` / `hy` 预设。
  - `onLLMFormatChange`：选中 Gemini 时自动填 base_url 和默认模型（已是 `gemini-` 开头的模型名不覆盖），并显示提示。
  - `saveLLMConfig` / `testLLMConnection`：预设值保存为 `api_format=openai`。
- `backend/.env.example`、`README.md`：补 Gemini 配置示例（注释形式）。
- 后端未改。各 Agent 独立模型配置弹窗未加预设（与 HY 保持一致，选「OpenAI 兼容」手填即可）。

## 验证

- `node --check frontend/js/model-settings.js` 通过。
- 用桩 DOM 验证 `_llmPresetFormat` 和 `onLLMFormatChange`，16 项断言通过：Gemini / HY 识别、普通 openai 不误判、自动填充、提示显隐、HY 行为不变。
- `pytest backend/tests/test_llm_http_providers.py` 5 项通过（后端未改，确认未破坏）。
- 未做：真实调用 Gemini 端点。需用户在设置页选「Google Gemini」填 Key 后点「测试 LLM 连接」。

## 遗留

兼容端点与现有 `openai` 路径的差距（本轮未处理）：

- 流式：`openai` 路径取全量后再包装，Gemini 不会逐字输出。
- 思考：未传 `reasoning_effort`，走模型默认思考强度。
- 图片输入：`openai` 路径不转换 image block。
- 多轮工具调用：Gemini 3 系列要求带回 `thought_signature`，现有循环只保留文本和 `tool_calls`，可能报 400，需实测。
