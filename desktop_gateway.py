"""在桌面端口访问已运行的本机 ADS 服务；不加载其配置或启动第二组后台任务。"""
from contextlib import asynccontextmanager

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, StreamingResponse
from starlette.routing import Route


def _headers(headers):
    skip = {b"connection", b"keep-alive", b"proxy-authenticate", b"proxy-authorization",
            b"te", b"trailer", b"transfer-encoding", b"upgrade", b"proxy-connection"}
    for key, value in headers:
        if key.lower() == b"connection":
            skip.update(token.strip().lower() for token in value.split(b","))
    return [(k.lower(), v) for k, v in headers if k.lower() not in skip]


def local_gateway(port):
    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncHTTPTransport(trust_env=False) as transport:
            app.state.transport = transport
            yield

    async def relay(scope, receive, send):
        request = Request(scope, receive)
        path = scope["raw_path"]
        if scope["query_string"]:
            path += b"?" + scope["query_string"]
        url = httpx.URL(scheme="http", host="127.0.0.1", port=port, raw_path=path)
        has_body = request.headers.get("content-length") or request.headers.get("transfer-encoding")
        outgoing = httpx.Request(scope["method"], url, headers=_headers(scope["headers"]),
                                 content=request.stream() if has_body else None,
                                 extensions={"timeout": {"connect": 3, "read": None, "write": None, "pool": 5}})
        try:
            upstream = await request.app.state.transport.handle_async_request(outgoing)
        except httpx.RequestError:
            await PlainTextResponse("本机业务服务未连接", status_code=503)(scope, receive, send)
            return
        try:
            response = StreamingResponse(upstream.aiter_raw(), status_code=upstream.status_code)
            response.raw_headers = _headers(upstream.headers.raw)
            # 兼容仍在运行的旧 Windows 后端：ES 模块不能以 text/plain 加载。
            if 200 <= upstream.status_code < 300 and scope["path"].startswith("/static/") and scope["path"].endswith((".mjs", ".js")):
                response.headers["content-type"] = "application/javascript"
            await response(scope, receive, send)
        finally:
            await upstream.aclose()

    # 直接挂载 ASGI 应用，保留原路径、上传流、文件 Range 和长时间 SSE。
    class Relay:
        __call__ = staticmethod(relay)

    return Starlette(routes=[Route("/{path:path}", Relay())], lifespan=lifespan)
