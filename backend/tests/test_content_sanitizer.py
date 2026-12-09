"""交付文件净化回归：保留源代码、合法中文注释和 Markdown。"""
import pytest

from content_sanitizer import find_content_defects, sanitize_delivery_files, strip_code_fences


def test_cli_tool_envelope_is_not_a_typescript_test():
    raw = "<tool_calls>\n<system_reminder>Inspect files first</system_reminder>\n</tool_calls>"
    assert find_content_defects(raw, "tests/vehicle.test.ts")
    assert find_content_defects("<system-reminder>Inspect files first</system-reminder>\n" + raw, "src/race.ts")
    assert not find_content_defects("const example = '<tool_calls>';\n", "example.ts")

REAL_CORRUPTED = '''已修复。两个文件此前都被误写入了上一轮会话的回复文本：

- `src/config/difficulty.ts` — 整段被替换成中文说明，已恢复为正确的 `DIFFICULTY_CONFIG` 常量表代码
- `src/config/constants.ts` — 文件头部混入了回复文本（`已修复。原文件混入了…`），已剔除，只保留常量本体

`difficulty.ts` 依赖 `constants.ts` 导出的 `MIN_GAP_HEIGHT`，所以两者必须一起修复才能编译。测试 16/16 通过。

`src/config/difficulty.ts` 完整内容：

```typescript
import type { DifficultyConfig } from "./difficulty.types";
import { MIN_GAP_HEIGHT } from "./constants";

export const DIFFICULTY_CONFIG: DifficultyConfig = Object.freeze({
  pipeSpeed: Object.freeze({
    initial: 2.0,
    ratePerScore: 0.02,
    min: 2.0,
    max: 6.0,
  }),
  gapHeight: Object.freeze({
    initial: 200,
    ratePerScore: -1.5,
    min: MIN_GAP_HEIGHT,
    max: 200,
  }),
});
```
'''

CASES = [
    ("纯围栏包裹", "```ts\nexport const A = 1;\n```", "a.ts", "export const A = 1;"),
    ("无语言标记", "```\nexport const A = 1;\n```", "a.ts", "export const A = 1;"),
    ("前置散文", "以下是实现：\n\n```ts\nexport const A = 1;\n```", "a.ts", "export const A = 1;"),
    ("后置散文", "```ts\nexport const A = 1;\n```\n\n测试已通过。", "a.ts", "export const A = 1;"),
    ("前后都有散文", "已修复。\n\n```py\nimport os\ndef f(): return 1\n```\n\n完成。", "a.py", "import os\ndef f(): return 1"),
    ("英文散文", "Here's the fix:\n\n```js\nexport const A = 1;\n```", "a.js", "export const A = 1;"),
]

UNTOUCHED = [
    ("普通 ts", "export const A = 1;\nexport const B = 2;\n", "a.ts"),
    ("中文注释源码", "// 难度参数表\nimport { X } from './x';\nexport const CFG = { a: 1 };\n", "a.ts"),
    ("纯中文注释多行", "/**\n * 难度参数唯一常量源（config-driven）。\n * 调平衡只需改这一处。\n */\nexport const C = 1;\n", "a.ts"),
    ("Python docstring", '"""模块说明：这是一个中文文档字符串，说明本模块用途。"""\nimport os\n\n\ndef f():\n    return os.getcwd()\n', "a.py"),
    ("markdown 保留围栏", "# 标题\n\n说明文字\n\n```ts\nconst a = 1;\n```\n", "README.md"),
    ("md 纯散文", "已修复。两个文件此前都被误写入了回复文本。\n", "notes.md"),
    ("源码含两个围栏块", "// docs:\n// ```\n// example\n// ```\nexport const A = 1;\n", "a.ts"),
    ("HTML", "<!DOCTYPE html>\n<html><body><h1>标题</h1></body></html>\n", "i.html"),
    ("JSON", '{\n  "name": "x",\n  "version": "1.0.0"\n}\n', "p.json"),
]

COMMENT_FIRST = [
    ("// 中文行注释", "// 难度参数表，已修复过一次\nexport const A = 1;\n", "a.ts"),
    ("/* 块注释", "/* 已完成的实现说明 */\nexport const A = 1;\n", "a.ts"),
    ("# Python 注释", "# 已修复：补上缺失的导入\nimport os\n", "a.py"),
    ("docstring", '"""已完成的模块说明。"""\nimport os\n', "a.py"),
    ("JSDoc", "/**\n * 已修复。说明如下：\n */\nexport const A = 1;\n", "a.ts"),
    ("HTML 注释", "<!-- 已修复：补上 meta -->\n<html></html>\n", "i.html"),
    ("SQL 注释", "-- 已修复：加了索引\nSELECT 1;\n", "q.sql"),
]

UNFENCED_TS = (
    "Typecheck passes. 已按要求修改 `src/scenes/GameScene.ts`，将占位文字替换为可编译的空壳类。\n\n"
    "修改后的完整文件内容：\n\n"
    "import Phaser from 'phaser';\n"
    "export class GameScene extends Phaser.Scene {}\n"
)

UNFENCED_JSON = (
    "已恢复 `package.json` 为有效的脚手架配置。\n\n"
    "修改后的完整文件内容如下（未用 markdown 代码块包裹）：\n\n"
    "{\n"
    '  "name": "phaser-game",\n'
    '  "private": true\n'
    "}\n\n"
    "说明：原文件内容为被误写入的占位文字（非有效 JSON）。\n"
)

UNFENCED_MJS = (
    "File written and verified working (it correctly flags the currently-corrupted `package.json`). Full content below.\n\n"
    "#!/usr/bin/env node\n"
    "import path from 'node:path';\n"
    "console.log(path.sep);\n"
)

def test_recover_typescript_from_model_response():
    path = "src/config/difficulty.ts"
    assert len(find_content_defects(REAL_CORRUPTED, path)) >= 2
    cleaned, note = strip_code_fences(REAL_CORRUPTED, path)
    assert note
    assert cleaned.strip() == REAL_CORRUPTED.split("```typescript\n", 1)[1].split("\n```", 1)[0]
    assert find_content_defects(cleaned, path) == []


@pytest.mark.parametrize("label,raw,path,want", CASES)
def test_strip_fenced_code(label, raw, path, want):
    assert strip_code_fences(raw, path)[0].strip() == want, label


@pytest.mark.parametrize("label,raw,path", UNTOUCHED + COMMENT_FIRST)
def test_preserve_clean_files(label, raw, path):
    assert strip_code_fences(raw, path) == (raw, None), label
    if not path.endswith((".md", ".txt")):
        assert find_content_defects(raw, path) == [], label


@pytest.mark.parametrize("prefix", ["已修复。文件内容如下：", "Here's the fixed file:"])
def test_flag_unfenced_reply(prefix):
    assert any("首行" in d for d in find_content_defects(prefix + "\nexport const A = 1;\n", "a.ts"))


@pytest.mark.parametrize("raw,path,want", [
    (UNFENCED_TS, "src/scenes/GameScene.ts", "import Phaser from 'phaser';\nexport class GameScene extends Phaser.Scene {}"),
    (UNFENCED_JSON, "package.json", '{\n  "name": "phaser-game",\n  "private": true\n}'),
    (UNFENCED_MJS, "scripts/verify-files.mjs", "#!/usr/bin/env node\nimport path from 'node:path';\nconsole.log(path.sep);"),
])
def test_recover_unfenced_code(raw, path, want):
    cleaned, _ = strip_code_fences(raw, path)
    assert cleaned.strip() == want
    assert find_content_defects(cleaned, path) == []


def test_sanitize_mixed_delivery():
    files = {
        "src/config/difficulty.ts": REAL_CORRUPTED,
        "src/config/constants.ts": "已修复。原文件混入了回复文本：\n\n```ts\nexport const MIN_GAP_HEIGHT = 100;\n```\n",
        "src/ok.ts": "export const OK = true;\n",
        "README.md": "# 项目\n\n```sh\nnpm i\n```\n",
    }
    out, warnings = sanitize_delivery_files(files, source="test")
    assert set(out) == set(files)
    assert out["src/config/difficulty.ts"].startswith("import type")
    assert out["src/config/constants.ts"].strip() == "export const MIN_GAP_HEIGHT = 100;"
    assert out["src/ok.ts"] == files["src/ok.ts"]
    assert out["README.md"] == files["README.md"]
    assert len(warnings) >= 2


@pytest.mark.parametrize("raw", ["", None, "```\n```", "```ts\nconst a=1;", "已修复。"])
def test_incomplete_input_does_not_raise(raw):
    strip_code_fences(raw, "a.ts")
    find_content_defects(raw or "", "a.ts")


@pytest.mark.parametrize("files", [{}, {"a.ts": None, "b.ts": 123}])
def test_preserve_non_text_entries(files):
    assert sanitize_delivery_files(files)[0] == files
