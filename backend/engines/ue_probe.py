"""探测 UCP 监听端口，不发送编辑器指令。"""
import asyncio


async def probe_ucp(host: str = "127.0.0.1", port: int = 9876, timeout: float = 2.0) -> bool:
    """快速探测 UCP 是否可达（不执行任何操作）"""
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port),
            timeout=timeout,
        )
        writer.close()
        try:
            await writer.wait_closed()
        except (OSError, RuntimeError):
            pass
        return True
    except Exception:
        return False
