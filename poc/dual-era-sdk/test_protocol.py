"""通过真实 SDK ASGI 入口发送报文。客户端独立写出线上的字段名。"""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from urllib.parse import quote

import httpx
import pytest

import simulator
from gateway import create_app
from simulator import JIRA, VIRUS, Definition, Generator, Store

MODERN = "2026-07-28"
VERSION = "io.modelcontextprotocol/protocolVersion"
CAPS = "io.modelcontextprotocol/clientCapabilities"
ACCEPT = "application/json, text/event-stream"
SESSION = "Mcp-Session-Id"
PV = "MCP-Protocol-Version"
CALL = {"name": "lookup", "arguments": {"ip": "192.0.2.1"}}
ISSUE = {"name": "lookup", "arguments": {"issue": "DEV-7"}}
CLEAN = "ip=192.0.2.1 → clean"
OPEN = "issue=DEV-7 → open"

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def store():
    return Store()


@asynccontextmanager
async def running(store, generator=None, *, json_response=True):
    app = create_app(store, generator, json_response=json_response)
    async with app.router.lifespan_context(app), client_for(app) as client:
        yield client


def client_for(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://proxy.test",
        headers={"Accept": ACCEPT},
        follow_redirects=False,
    )


@pytest.fixture
async def client(store):
    async with running(store) as client:
        yield client


def auth(token):
    return {"Authorization": f"Bearer {token}"} if token else {}


def rpc(method, params=None, serial=1):
    message = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        message["params"] = params
    if serial is not None:
        message["id"] = serial
    return message


def modern(method, params=None, version=MODERN):
    headers = {PV: version, "Mcp-Method": method}
    if method == "tools/call":
        headers["Mcp-Name"] = params["name"]
    body = rpc(method, {"_meta": {VERSION: version, CAPS: {}}, **(params or {})})
    return headers, body


async def post(client, path, token, method="tools/list", params=None):
    headers, body = modern(method, params)
    response = await client.post(path, headers={**auth(token), **headers}, json=body)
    assert SESSION not in response.headers
    return response


def result(response, serial=1, *, sse=False):
    assert response.status_code == 200
    mime = response.headers["content-type"].split(";")[0]
    if sse:
        assert mime == "text/event-stream"
        frames = response.text.replace("\r\n", "\n").split("\n\n")
        payloads = [
            json.loads(line[5:])
            for frame in frames
            for line in frame.splitlines()
            if line.startswith("data:") and line[5:].strip()
        ]
        message = payloads[-1]
    else:
        assert mime == "application/json"
        message = response.json()
    assert message["jsonrpc"] == "2.0" and message["id"] == serial
    assert "error" not in message
    return message["result"]


def executed(data, expected):
    assert not data.get("isError", False)
    assert [(block["type"], block["text"]) for block in data["content"]] == [("text", expected)]


def schema(data, parameter):
    (tool,) = data["tools"]
    assert tool["name"] == "lookup"
    assert tool["inputSchema"] == {
        "type": "object",
        "required": [parameter],
        "properties": {parameter: {"type": "string", "minLength": 1}},
        "additionalProperties": False,
    }


async def handshake(client, path, token, version, *, legacy_client=False, sse=False):
    init = rpc(
        "initialize",
        {
            "protocolVersion": version,
            "capabilities": {},
            "clientInfo": {"name": "legacy-client" if legacy_client else "fixture", "version": "1"},
        },
    )
    response = await client.post(path, headers=auth(token), json=init)
    info = result(response, sse=sse)
    assert info["protocolVersion"] == version
    assert "tools" in info["capabilities"]
    sid = response.headers[SESSION]
    assert sid
    headers = {**auth(token), SESSION: sid}
    if not legacy_client:
        headers[PV] = version
    ack = await client.post(
        path, headers=headers, json=rpc("notifications/initialized", serial=None)
    )
    assert (ack.status_code, ack.content) == (202, b"")
    return headers


@pytest.mark.parametrize("version", ["2025-06-18", "2025-11-25", MODERN])
async def test_poc01_same_url(client, store, version):
    if version == MODERN:
        info = result(await post(client, VIRUS, store.token_a, "server/discover"))
        assert info["resultType"] == "complete"
        assert MODERN in info["supportedVersions"]
        assert "tools" in info["capabilities"]
        assert (info["ttlMs"], info["cacheScope"]) == (0, "private")
        schema(result(await post(client, VIRUS, store.token_a)), "ip")
        executed(result(await post(client, VIRUS, store.token_a, "tools/call", CALL)), CLEAN)
    else:
        headers = await handshake(client, VIRUS, store.token_a, version)
        listed = result(await client.post(VIRUS, headers=headers, json=rpc("tools/list", {}, 2)), 2)
        assert "resultType" not in listed
        schema(listed, "ip")
        called = await client.post(VIRUS, headers=headers, json=rpc("tools/call", CALL, 3))
        executed(result(called, 3), CLEAN)


async def test_poc02_same_name(client, store):
    store.grants["A"].add(JIRA)

    async def check(path, parameter, good, bad, expected):
        schema(result(await post(client, path, store.token_a)), parameter)
        executed(result(await post(client, path, store.token_a, "tools/call", good)), expected)
        wrong = await post(client, path, store.token_a, "tools/call", bad)
        assert wrong.json()["error"]["code"] == -32602

    await asyncio.gather(
        check(VIRUS, "ip", CALL, ISSUE, CLEAN), check(JIRA, "issue", ISSUE, CALL, OPEN)
    )


async def test_poc03_isolation(client, store, caplog):
    caplog.set_level(logging.DEBUG, logger="mcp")
    caplog.set_level(logging.INFO, logger="poc.access")
    for token in [None, "unknown"]:
        assert (await post(client, JIRA, token)).status_code == 401
    for method, params in [("tools/list", None), ("tools/call", ISSUE), ("server/discover", None)]:
        denied = await post(client, JIRA, store.token_a, method, params)
        assert (denied.status_code, denied.content) == (403, b"")
    path = f"{JIRA}?token={store.token_b}"
    assert (await post(client, path, store.token_a)).status_code == 401
    assert (await post(client, path + "&token=other", None)).status_code == 401
    executed(result(await post(client, path, None, "tools/call", ISSUE)), OPEN)
    executed(result(await post(client, JIRA, store.token_b, "tools/call", ISSUE)), OPEN)
    assert f"POST {JIRA}" in caplog.text
    assert all(token not in caplog.text for token in (store.token_a, store.token_b))


async def test_poc04_next_request(client, store):
    headers = await handshake(client, VIRUS, store.token_a, "2025-11-25")

    async def legacy(method, params, serial):
        return await client.post(VIRUS, headers=headers, json=rpc(method, params, serial))

    schema(result(await legacy("tools/list", {}, 2), 2), "ip")
    store.tools[VIRUS]["lookup"] = Definition("domain", "updated")
    schema(result(await legacy("tools/list", {}, 3), 3), "domain")
    schema(result(await post(client, VIRUS, store.token_a)), "domain")
    stale = await post(client, VIRUS, store.token_a, "tools/call", CALL)
    assert stale.json()["error"]["code"] == -32602
    updated = {"name": "lookup", "arguments": {"domain": "example.org"}}
    executed(result(await legacy("tools/call", updated, 4), 4), "domain=example.org → updated")
    executed(
        result(await post(client, VIRUS, store.token_a, "tools/call", updated)),
        "domain=example.org → updated",
    )
    store.disabled.add(VIRUS)
    assert (await legacy("tools/list", {}, 5)).status_code == 404
    assert (await post(client, VIRUS, store.token_a, "tools/call", updated)).status_code == 404
    store.disabled.clear()
    store.grants["A"].clear()
    assert (await legacy("tools/call", updated, 6)).status_code == 403
    assert (await post(client, VIRUS, store.token_a)).status_code == 403


async def test_poc04_change_tool_set(client, store):
    store.tools[JIRA]["assign"] = Definition("owner", "assigned")
    listing = result(await post(client, JIRA, store.token_b))
    assert {tool["name"] for tool in listing["tools"]} == {"lookup", "assign"}
    args = {"name": "assign", "arguments": {"owner": "tester"}}
    executed(
        result(await post(client, JIRA, store.token_b, "tools/call", args)),
        "owner=tester → assigned",
    )
    schema(result(await post(client, VIRUS, store.token_a)), "ip")
    forbidden = await post(client, JIRA, store.token_a, "tools/call", args)
    assert forbidden.status_code == 403
    del store.tools[JIRA]["assign"]
    missing = await post(client, JIRA, store.token_b, "tools/call", args)
    assert missing.json()["error"]["code"] == -32602
    schema(result(await post(client, JIRA, store.token_b)), "issue")


async def test_poc05_sessions(client, store):
    store.grants["B"].add(VIRUS)
    store.grants["A"].add(JIRA)
    sessions = await asyncio.gather(
        *(
            handshake(client, path, token, "2025-11-25")
            for path, token in [(VIRUS, store.token_a), (JIRA, store.token_b)] * 4
        )
    )
    assert len({h[SESSION] for h in sessions}) == len(sessions)
    for i, headers in enumerate(sessions):
        path, args, text = (JIRA, ISSUE, OPEN) if i % 2 else (VIRUS, CALL, CLEAN)
        executed(
            result(await client.post(path, headers=headers, json=rpc("tools/call", args, 2)), 2),
            text,
        )

    first = sessions[0]
    for path, headers in [
        (JIRA, first),
        (VIRUS, {**first, **auth(store.token_b)}),
        (VIRUS, {**first, SESSION: "unknown"}),
    ]:
        assert (
            await client.post(path, headers=headers, json=rpc("tools/list", {}, 3))
        ).status_code == 404
    assert (
        await client.post(VIRUS, headers=auth(store.token_a), json=rpc("tools/list"))
    ).status_code == 400
    assert (await client.delete(VIRUS, headers=first)).status_code == 200
    assert (
        await client.post(VIRUS, headers=first, json=rpc("tools/list", {}, 4))
    ).status_code == 404
    schema(
        result(await client.post(VIRUS, headers=sessions[2], json=rpc("tools/list", {}, 3)), 3),
        "ip",
    )


async def test_poc05_idle_expiry_and_rotation(store):
    app = create_app(store, session_idle_timeout=0.1)
    async with app.router.lifespan_context(app), client_for(app) as client:
        headers = await handshake(client, VIRUS, store.token_a, "2025-11-25")
        store.token_a = Store().token_a
        assert (
            await client.post(VIRUS, headers=headers, json=rpc("tools/list"))
        ).status_code == 401
        headers.update(auth(store.token_a))
        assert (
            await client.post(VIRUS, headers=headers, json=rpc("tools/list"))
        ).status_code == 404
        fresh = await handshake(client, VIRUS, store.token_a, "2025-11-25")
        assert fresh[SESSION] != headers[SESSION]
        schema(
            result(await client.post(VIRUS, headers=fresh, json=rpc("tools/list", {}, 2)), 2), "ip"
        )
        await asyncio.sleep(0.25)
        assert (
            await client.post(VIRUS, headers=fresh, json=rpc("tools/list", {}, 3))
        ).status_code == 404


async def test_poc06_no_discover(client, store):
    data = result(await post(client, JIRA, store.token_b, "tools/call", ISSUE))
    assert data["resultType"] == "complete"
    executed(data, OPEN)
    listed = result(await post(client, VIRUS, store.token_a))
    assert listed["resultType"] == "complete"
    assert (listed["ttlMs"], listed["cacheScope"]) == (0, "private")
    schema(listed, "ip")


@pytest.mark.parametrize(
    "case, code",
    [
        ("no-version", -32020),
        ("no-headers", -32020),
        ("legacy-version", -32020),
        ("no-method", -32020),
        ("no-name", -32020),
        ("wrong-method", -32020),
        ("wrong-name", -32020),
        ("wrong-version", -32020),
        ("unsupported", -32022),
        ("no-meta", -32602),
        ("no-capabilities", -32602),
        ("no-body-version", -32602),
    ],
)
async def test_poc07_headers(client, store, case, code):
    headers, body = modern("tools/call", CALL)
    meta = body["params"]["_meta"]
    match case:
        case "no-version":
            del headers[PV]
        case "no-headers":
            headers.clear()
        case "legacy-version":
            headers[PV] = "2025-11-25"
        case "no-method":
            del headers["Mcp-Method"]
        case "no-name":
            del headers["Mcp-Name"]
        case "wrong-method":
            headers["Mcp-Method"] = "tools/list"
        case "wrong-name":
            headers["Mcp-Name"] = "other"
        case "wrong-version":
            headers[PV] = "2099-01-01"
        case "unsupported":
            headers[PV] = meta[VERSION] = "2099-01-01"
        case "no-meta":
            del body["params"]["_meta"]
        case "no-capabilities":
            del meta[CAPS]
        case "no-body-version":
            del meta[VERSION]
    response = await client.post(VIRUS, headers={**auth(store.token_a), **headers}, json=body)
    assert response.status_code == 400 and SESSION not in response.headers
    error = response.json()
    assert error["id"] == 1 and error["error"]["code"] == code
    if case == "unsupported":
        assert MODERN in error["error"]["data"]["supported"]
        assert error["error"]["data"]["requested"] == "2099-01-01"


async def test_poc07_bad_rpc(client, store):
    headers, body = modern("tools/list")
    headers.update(auth(store.token_a))
    headers["Content-Type"] = "application/json"
    for content, code in [(b"{", -32700), (b"[]", -32600)]:
        response = await client.post(VIRUS, headers=headers, content=content)
        assert (response.status_code, response.json()["error"]["code"]) == (400, code)
    repeated = [*headers.items(), ("Mcp-Method", "tools/list")]
    response = await client.post(VIRUS, headers=repeated, json=body)
    assert (response.status_code, response.json()["error"]["code"]) == (400, -32020)
    unknown = await post(client, VIRUS, store.token_a, "tools/unknown")
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (404, -32601)


@pytest.mark.parametrize("method", ["server/discover", "tools/list", "tools/call"])
async def test_poc07_no_downgrade_in_live_session(client, store, method):
    headers = await handshake(client, VIRUS, store.token_a, "2025-06-18")
    del headers[PV]
    _, body = modern(method, CALL if method == "tools/call" else None)
    response = await client.post(VIRUS, headers=headers, json=body)
    assert response.status_code == 400 and response.json()["error"]["code"] == -32020
    schema(
        result(await client.post(VIRUS, headers=headers, json=rpc("tools/list", {}, 2)), 2), "ip"
    )


@pytest.mark.parametrize("sse", [True, False])
async def test_poc08_formats(store, sse):
    async with running(store, json_response=not sse) as client:
        headers = await handshake(client, JIRA, store.token_b, "2025-11-25", sse=sse)
        response = await client.post(JIRA, headers=headers, json=rpc("tools/call", ISSUE, 2))
        executed(result(response, 2, sse=sse), OPEN)
        headers, body = modern("tools/call", CALL)
        if sse:
            body["params"]["_meta"]["progressToken"] = "probe"
        response = await client.post(VIRUS, headers={**auth(store.token_a), **headers}, json=body)
        executed(result(response, sse=sse), CLEAN)
        if sse:
            assert "notifications/progress" in response.text
            assert "probe" in response.text
            # 即便允许 SSE，快速完成且无进度事件的 Modern 请求仍会返回 JSON。
            executed(result(await post(client, VIRUS, store.token_a, "tools/call", CALL)), CLEAN)


async def test_poc09_routes(client, store):
    for path in [VIRUS + "/", VIRUS + "/mcp", "/mcp" + VIRUS, "/mcp", "/Security/Unknown"]:
        response = await post(client, path, store.token_a)
        assert response.status_code == 404 and "location" not in response.headers
    ok = await post(client, VIRUS, store.token_a)
    assert "location" not in ok.headers and not ok.history
    schema(result(ok), "ip")


async def test_poc10_proxy(store, monkeypatch):
    # 在 SDK 调用的业务处理器中检查，而非仅检查 httpx 发出的请求。
    app = create_app(store)
    observed = []
    original = simulator.current_tools

    def inspect(ctx):
        request = ctx.request
        observed.append(
            (
                ctx.method,
                request.url.scheme,
                request.headers["host"],
                request.headers["origin"],
                request.headers["authorization"] == auth(store.token_a)["Authorization"],
                request.headers[PV],
                request.headers["mcp-method"],
                request.headers["mcp-name"],
            )
        )
        return original(ctx)

    monkeypatch.setattr(simulator, "current_tools", inspect)
    headers, body = modern("tools/call", CALL)
    headers.update(auth(store.token_a))
    headers.update({"Host": "proxy.test", "Origin": "https://proxy.test"})
    async with app.router.lifespan_context(app), client_for(app) as client:
        response = await client.post(VIRUS, headers=headers, json=body)
        executed(result(response), CLEAN)
        assert (
            "tools/call",
            "https",
            "proxy.test",
            "https://proxy.test",
            True,
            MODERN,
            "tools/call",
            "lookup",
        ) in observed
        bad_host = {**headers, "Host": "other.test"}
        assert (await client.post(VIRUS, headers=bad_host, json=body)).status_code == 421
        headers["Origin"] = "https://other.test"
        assert (await client.post(VIRUS, headers=headers, json=body)).status_code == 403


@pytest.mark.parametrize("timeout", [False, True])
async def test_poc11_async_generator(store, timeout):
    generator = Generator(delay=5 if timeout else 0.35, timeout=0.35 if timeout else 2)
    app = create_app(store, generator)
    async with app.router.lifespan_context(app), client_for(app) as slow, client_for(app) as fast:
        task = asyncio.create_task(post(slow, VIRUS, store.token_a, "tools/call", CALL))
        await asyncio.wait_for(generator.started.wait(), 1)
        listed = await asyncio.wait_for(post(fast, JIRA, store.token_b), 0.25)
        schema(result(listed), "issue")
        assert not task.done()
        data = result(await asyncio.wait_for(task, 1))
        if timeout:
            assert data["isError"] is True and data["content"][0]["text"] == "生成超时"
        else:
            executed(data, CLEAN)


@pytest.mark.parametrize("sse", [False, True])
async def test_poc12_legacy_client(sse):
    store = Store()
    store.token_a += "+/="
    url = f"{VIRUS}?token={quote(store.token_a, safe='')}"
    requests = []

    async def capture(request):
        requests.append(request)

    async with running(store, json_response=not sse) as client:
        client.event_hooks["request"].append(capture)
        headers = await handshake(client, url, None, "2024-11-05", legacy_client=True, sse=sse)
        listing = await client.post(url, headers=headers, json=rpc("tools/list", {}, 2))
        schema(result(listing, 2, sse=sse), "ip")
        call = await client.post(url, headers=headers, json=rpc("tools/call", CALL, 3))
        executed(result(call, 3, sse=sse), CLEAN)

    assert len(requests) == 4
    for i, request in enumerate(requests):
        assert request.url.raw_path == url.encode()
        assert request.headers.get(SESSION) == (headers[SESSION] if i else None)
        assert all(
            name not in request.headers for name in (PV, "Mcp-Method", "Mcp-Name", "Authorization")
        )
        assert "_meta" not in json.loads(request.content).get("params", {})
