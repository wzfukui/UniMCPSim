"""离线验证验收规则和测试计数，禁止访问模型或 MCP 服务。"""

import json
from types import SimpleNamespace

import httpx
import pytest

from acceptance_environments import consistent_office_hosts
from test_mcp_client import MCPClientTester, tool_call_ok
import ai_generator


def test_offline_config_reload(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_MODEL", "offline-first")
    monkeypatch.setattr(ai_generator, "DatabaseManager",
                        lambda: SimpleNamespace(get_llm_config=lambda: None))
    model = ai_generator.AIResponseGenerator()
    assert model.model == "offline-first" and model.client is None and not model.enabled
    monkeypatch.setenv("OPENAI_MODEL", "offline-second")
    model.reload_config()
    assert model.model == "offline-second" and model.client is None and not model.enabled


def test_consistency_requires_two_digit_host_in_all_three_responses():
    valid = {"message": "终端PC-FIN-01已注册"}
    assert consistent_office_hosts([valid] * 3)
    for wrong in ("PC-FIN-1", "PC-FIN-011", "PC-FIN-01A", "PC-IT-01", ""):
        assert not consistent_office_hosts([{"host": wrong}] * 3)
    for wrong in ("PC-FIN-02", "PC-FIN-01 或 PC-FIN-012", ""):
        assert not consistent_office_hosts([valid, valid, {"host": wrong}])


def test_legacy_tool_errors_are_not_success():
    def reply(body):
        return {"jsonrpc": "2.0", "id": 2,
                "result": {"content": [{"type": "text", "text": json.dumps(body)}]}}

    assert tool_call_ok(reply({"success": True}))
    assert not tool_call_ok(reply({"error": "Missing required parameter", "code": 400}))
    assert not tool_call_ok(reply({"success": False}))
    assert not tool_call_ok({"jsonrpc": "2.0", "id": 2, "error": {"code": 403}})


@pytest.mark.parametrize("response,counts", [
    (httpx.Response(200, text='event: message\ndata: {"jsonrpc":"2.0","id":100,"result":{"resources":[]}}\n\n'),
     (1, 0, 0)),
    (httpx.Response(200, json={"jsonrpc": "2.0", "id": 100, "error": {"code": -32601, "message": "Method not found"}}),
     (0, 0, 1)),
    (httpx.Response(200, json={"jsonrpc": "2.0", "id": 100, "error": {"code": -32603}}), (0, 1, 0)),
    (httpx.Response(200, json={"jsonrpc": "2.0", "id": 100, "result": {}}), (0, 1, 0)),
    (httpx.Response(200, json={"jsonrpc": "2.0", "id": 100, "result": {"resources": {}}}), (0, 1, 0)),
    (httpx.Response(200, text="invalid"), (0, 1, 0)),
    (httpx.Response(503), (0, 1, 0)),
    (httpx.ConnectError("offline"), (0, 1, 0)),
])
def test_resource_result_counts(monkeypatch, response, counts):
    def post(*args, **kwargs):
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(httpx.Client, "post", post)
    tester = MCPClientTester()
    tester.token = "offline"
    assert tester.test_mcp_resources_list() is (counts[1] == 0)
    assert (tester.passed_tests, tester.failed_tests, tester.skipped_tests) == counts
