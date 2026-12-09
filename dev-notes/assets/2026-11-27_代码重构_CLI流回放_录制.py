"""录下指定回放测试实际产出的事件，用 Pillow 导出离线 GIF；需安装测试依赖。"""
import argparse
from pathlib import Path
import sys
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont
import pytest

ROOT = Path(__file__).resolve().parents[2]
TEST = ROOT / "backend/tests/test_cli_stream_replay.py"
OUTPUT = Path(__file__).with_suffix(".gif")


def capture():
    sys.path.insert(0, str(ROOT / "backend"))
    events = []
    with patch("dotenv.load_dotenv"), patch("dotenv.dotenv_values", return_value={}):
        from llm_client import LLMClient
        original = LLMClient._call_cli_stream

        async def record(self, *args, **kwargs):
            async for event in original(self, *args, **kwargs):
                events.append(event)
                yield event

        with patch.object(LLMClient, "_call_cli_stream", record):
            status = pytest.main(["-p", "no:cacheprovider", "--disable-warnings", "--tb=short",
                                  str(TEST) + "::test_recorded_frames_tools_and_usage_arrive_in_order"])
    if status != 0 or not events or events[-1]["type"] != "stop":
        raise RuntimeError("测试未通过或未收到终止事件，不生成录制")
    return events


def render(events, font_path):
    fonts = {size: ImageFont.truetype(str(font_path), size) for size in (16, 19, 24, 31)}
    labels = {"cli_session_id": "会话", "thinking_delta": "思考片段", "text_delta": "公开正文",
              "cli_tool_start": "工具调用", "cli_tool_result": "工具答复", "stop": "结束与用量"}
    rows, images, usage = [], [], {}
    for index, event in enumerate([None, *events]):
        if event:
            kind = event["type"]
            usage = event.get("usage", usage)
            detail = (event.get("delta") or event.get("result") or event.get("name") or
                      event.get("session_id") or event.get("stop_reason"))
            rows.append((labels[kind], detail))
        canvas = Image.new("RGB", (820, 490), "#111826")
        draw = ImageDraw.Draw(canvas)
        draw.text((30, 21), "CLI 流回放", fill="#f2f6fb", font=fonts[31])
        draw.text((34, 67), f"实际入口事件   {index} / {len(events)}    ·    离线测试样本",
                  fill="#9cb0c8", font=fonts[16])
        for n, (label, detail) in enumerate(rows):
            y = 115 + n * 43
            color = "#89dfd4" if n == len(rows) - 1 else "#b0c0d4"
            draw.text((35, y), f"{n + 1:02d}   {label}", fill=color, font=fonts[19])
            draw.text((235, y), detail, fill=color, font=fonts[19])
        draw.rounded_rectangle((25, 392, 795, 463), radius=10, fill="#243044")
        draw.text((42, 410), "本轮用量", fill="#b1c0d3", font=fonts[24])
        draw.text((203, 410), f"输入  {usage.get('input_tokens', '—')}     输出  {usage.get('output_tokens', '—')}",
                  fill="#fbda8b", font=fonts[24])
        images.append(canvas)
    images[0].save(OUTPUT, save_all=True, append_images=images[1:], loop=0,
                   duration=[950] + [1000] * (len(images) - 2) + [2600], disposal=2)
    with Image.open(OUTPUT) as gif:
        assert gif.n_frames == len(events) + 1
    print(f"{OUTPUT.name}: {len(images)} frames")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--font", type=Path, help="可选中文字体路径")
    args = cli.parse_args()
    choices = [args.font, Path("C:/Windows/Fonts/msyh.ttc"),
               Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")]
    font = next((p for p in choices if p and p.is_file()), None)
    if not font:
        cli.error("未找到中文字体，请指定 --font")
    render(capture(), font)
