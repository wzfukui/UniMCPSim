"""产品路径与凭据适配。协议分派、会话和响应序列化均由 SDK 负责。"""

import logging
from hashlib import sha256

from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.transport_security import (
    RequestBodyLimitMiddleware,
    TransportSecuritySettings,
)
from mcp.shared.inbound import InboundLadderRejection, classify_inbound_request
from mcp_types import CLIENT_CAPABILITIES_META_KEY, PROTOCOL_VERSION_META_KEY
from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS
from pydantic_core import from_json
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from simulator import Generator, Store, build_server


def credential(request: Request) -> str | None:
    auth = request.headers.getlist("authorization")
    query = request.query_params.getlist("token")
    if len(auth) + len(query) != 1:
        return None
    if query:
        return query[0]
    scheme, _, value = auth[0].partition(" ")
    return value if scheme.lower() == "bearer" else None


def check_legacy_route(request: Request, body: bytes) -> Response | None:
    """仅检查会落入握手分支的 POST，避免 Modern 缺头降级。"""
    try:
        message = from_json(body)
    except ValueError:
        return None  # 解析错误交给传输层
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        return None
    params = message.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    modern = (
        message["method"] == "server/discover"
        or "mcp-method" in request.headers
        or "mcp-name" in request.headers
        or isinstance(meta, dict)
        and (PROTOCOL_VERSION_META_KEY in meta or CLIENT_CAPABILITIES_META_KEY in meta)
    )
    if modern:
        verdict = classify_inbound_request(message, headers=request.headers)
        if isinstance(verdict, InboundLadderRejection):
            error = {"code": verdict.code, "message": verdict.message}
            if verdict.data is not None:
                error["data"] = verdict.data
            return JSONResponse(
                {"jsonrpc": "2.0", "id": message.get("id"), "error": error}, status_code=400
            )
    if message["method"] != "initialize" and "mcp-session-id" not in request.headers:
        return Response(status_code=400)
    return None


class ProductGateway:
    def __init__(self, app: ASGIApp, store: Store):
        self.app = app
        self.store = store

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        request = Request(scope, receive)
        path = scope["path"]
        if path not in self.store.tools or path in self.store.disabled:
            return await Response(status_code=404)(scope, receive, send)
        token = credential(request)
        subject = self.store.authenticate(token)
        if not token or subject is None:
            return await Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})(
                scope, receive, send
            )
        if path not in self.store.grants[subject]:
            return await Response(status_code=403)(scope, receive, send)

        logging.getLogger("poc.access").info("%s %s", request.method, path)
        # SDK 按 client_id、issuer、subject 绑定会话。这里不向主体写入原始凭据。
        scope["user"] = AuthenticatedUser(
            AccessToken(
                token="", client_id=path, subject=sha256(token.encode()).hexdigest(), scopes=[]
            )
        )
        request.state.tools = self.store.tools[path].copy()
        version = request.headers.get("mcp-protocol-version")
        if request.method == "POST" and (version is None or version in HANDSHAKE_PROTOCOL_VERSIONS):
            # 外层 SDK 请求体大小限制中间件已将有界请求体合并为一帧。回放一次后继续传递断连事件。
            first = await receive()
            if first["type"] != "http.request":
                return
            rejection = check_legacy_route(request, first.get("body", b""))
            if rejection is not None:
                return await rejection(scope, receive, send)
            pending = [first]

            async def replay():
                return pending.pop() if pending else await receive()

            return await self.app(scope, replay, send)
        await self.app(scope, receive, send)


def create_app(
    store: Store,
    generator: Generator | None = None,
    *,
    json_response: bool = True,
    session_idle_timeout: float = 300,
):
    server = build_server(generator or Generator())
    app = server.streamable_http_app(
        streamable_http_path="/{category}/{product}",
        json_response=json_response,
        stateless_http=False,
        session_idle_timeout=session_idle_timeout,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:9190", "localhost:9190", "proxy.test"],
            allowed_origins=[
                "http://127.0.0.1:9190",
                "http://localhost:9190",
                "https://proxy.test",
            ],
        ),
    )
    app.router.redirect_slashes = False
    app.add_middleware(ProductGateway, store=store)
    app.add_middleware(RequestBodyLimitMiddleware, max_body_size=1024 * 1024)
    return app


if __name__ == "__main__":
    import os

    import uvicorn

    a, b = os.getenv("POC_TOKEN_A"), os.getenv("POC_TOKEN_B")
    if not a or not b or a == b:
        raise SystemExit("请设置两个不同的临时测试凭据 POC_TOKEN_A、POC_TOKEN_B")
    # SDK 默认有记录会话标识的诊断日志，PoC 命令行入口只输出受控的访问日志。
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("mcp").setLevel(logging.ERROR)
    uvicorn.run(create_app(Store(a, b)), host="127.0.0.1", port=9190, access_log=False)
