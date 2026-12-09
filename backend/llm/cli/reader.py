"""从 CLI 管道读取协议记录，保留正文和用量供结束或中断时保存。"""
import asyncio
from dataclasses import dataclass, field
import logging

from llm.cli.agy import AgyStreamParser
from llm.cli.stream_parser import parse_stream_line

logger = logging.getLogger("llm")


@dataclass
class StreamOutput:
    finished: bool = False
    text: str = ""
    usage: dict = field(default_factory=lambda: {"input_tokens": None, "output_tokens": None})


async def _records(stream):
    """一次丢弃一条超长记录，即使它横跨多次管道写入。"""
    skipping = False
    while True:
        try:
            raw = await stream.readuntil(b"\n")
        except asyncio.LimitOverrunError as exc:
            if not skipping:
                logger.warning("CLI 单行过长，忽略本行并继续读取")
            skipping = True
            # consumed 不含换行；留给下一次 readuntil 识别本行结束。
            remaining = exc.consumed
            while remaining:
                count = min(remaining, 65536)
                await stream.readexactly(count)
                remaining -= count
            continue
        except asyncio.IncompleteReadError as exc:
            if exc.partial and not skipping:
                yield exc.partial
            return
        if not skipping:
            yield raw
        skipping = False


async def read_stdout(stream, queue, output, resume_session_id, cli_type=""):
    count = 0
    agy = AgyStreamParser(resume_session_id) if cli_type == "agy" else None
    try:
        async for record in _records(stream):
            line = record.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            count += 1
            if count <= 3 or count % 2000 == 0:
                logger.info("CLI stdout 已收 %d 行（累计 %d 字符）", count, len(output.text))
            parsed = agy.parse(line, output.text) if agy else parse_stream_line(line, output.text, resume_session_id)
            if parsed is None:
                continue
            events, usage = parsed
            if usage:
                output.usage = usage
            for kind, payload in events:
                if kind == "text":
                    output.text += payload
                elif kind == "resume_failed":
                    logger.warning("CLI 无法恢复旧会话，需要重新建立会话")
                await queue.put((kind, payload))
    except Exception as exc:
        logger.warning("CLI stdout 读取失败: %s", exc)
    finally:
        queue.put_nowait(None)


async def read_stderr(stream, decode, lines, on_line=None):
    count = 0
    async for record in _records(stream):
        line = decode(record).strip()
        if line:
            if on_line is not None:
                on_line(line)
            count += 1
            if count <= 10:
                lines.append(line)
    if count:
        logger.warning("CLI stderr (%d lines): %s", count, "\n".join(lines))
