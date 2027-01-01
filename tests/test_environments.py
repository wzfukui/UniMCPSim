#!/usr/bin/env python3
"""模拟环境（Environment）MVP 离线测试。

不依赖真实大模型：AI 部分用桩替代，重点验证数据模型、提示词组装、
记忆写回/筛选/压缩/预算、环境隔离、权限过滤与未绑定 Token 兼容。
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from models import (  # noqa: E402
    DatabaseManager,
    User,
    Token,
    Application,
    AppPermission,
    Environment,
    EnvironmentMemory,
)
import environment_service as env_mod  # noqa: E402
from environment_service import EnvironmentService  # noqa: E402


# --------------------------------------------------------------------------
# 夹具
# --------------------------------------------------------------------------

def _add_app(session, name, category, display_name):
    app = Application(
        name=name,
        category=category,
        display_name=display_name,
        description=f"{display_name} 模拟应用",
        template={
            "actions": [
                {
                    "name": "check_ip",
                    "display_name": "查询 IP",
                    "description": "查询 IP 情报",
                    "parameters": [{"key": "ip", "type": "String", "required": True}],
                },
                {
                    "name": "block_ip",
                    "display_name": "封禁 IP",
                    "description": "封禁 IP",
                    "parameters": [{"key": "ip", "type": "String", "required": True}],
                },
            ]
        },
        enabled=True,
    )
    session.add(app)
    session.flush()
    return app


@pytest.fixture()
def world(tmp_path):
    db = DatabaseManager(f"sqlite:///{tmp_path / 'env-test.db'}")
    session = db.get_session()
    user = User(username="admin", password_hash="x", is_admin=True)
    session.add(user)
    session.flush()
    cmdb = _add_app(session, "cmdb", "IT", "资产管理")
    ti = _add_app(session, "threatbook", "ThreatIntelligence", "威胁情报")
    fw = _add_app(session, "usg", "Firewall", "防火墙")
    token_unbound = Token(name="未绑定Token", user_id=user.id)
    session.add(token_unbound)
    session.flush()
    for app in (cmdb, ti, fw):
        session.add(AppPermission(token_id=token_unbound.id, application_id=app.id))
    session.commit()
    info = {
        "db": db,
        "user_id": user.id,
        "apps": {"cmdb": cmdb.id, "ti": ti.id, "fw": fw.id},
        "token_unbound": token_unbound.id,
    }
    session.close()
    svc = EnvironmentService(db)
    yield db, svc, info
    db.engine.dispose()


def _bind_token(db, user_id, env_id, app_ids, name="绑定Token"):
    session = db.get_session()
    token = Token(name=name, user_id=user_id, environment_id=env_id)
    session.add(token)
    session.flush()
    for app_id in app_ids:
        session.add(AppPermission(token_id=token.id, application_id=app_id))
    session.commit()
    token_id = token.id
    session.close()
    return token_id


def _seed_memory(db, env_id, app_id, action, input_text, output_text, status="success"):
    session = db.get_session()
    memory = EnvironmentMemory(
        environment_id=env_id,
        application_id=app_id,
        action=action,
        input=input_text,
        output=output_text,
        status=status,
    )
    session.add(memory)
    session.commit()
    mid = memory.id
    session.close()
    return mid


# --------------------------------------------------------------------------
# 压缩 / 截断 / 关键词
# --------------------------------------------------------------------------

def test_estimate_and_truncate_tokens():
    assert env_mod.estimate_tokens("") == 0
    assert env_mod.estimate_tokens("你好世界") >= 2
    text = "你好世界" * 50
    cut = env_mod.truncate_to_tokens(text, 20)
    assert cut.endswith(env_mod.TRUNCATION_MARKER)
    assert env_mod.estimate_tokens(cut) <= 20 + env_mod.estimate_tokens(env_mod.TRUNCATION_MARKER)


def test_compress_json_removes_whitespace_redacts_and_trims_arrays():
    payload = {
        "ip": "10.20.30.40",
        "password": "p@ssw0rd",
        "api_token": "secret-token",
        "items": list(range(50)),
        "note": "  多   余   空  格  ",
    }
    compressed = env_mod.compress_json(payload)
    assert '"ip":"10.20.30.40"' in compressed and '": ' not in compressed
    assert "p@ssw0rd" not in compressed
    assert "secret-token" not in compressed
    assert "***" in compressed
    assert '"$truncated":true' in compressed and '"total":50' in compressed


def test_compress_json_dedupes_repeated_large_fields():
    big = {"rows": [{"id": i, "name": "x" * 60} for i in range(4)]}
    compressed = env_mod.compress_json({"first": big, "second": big})
    assert "与上文重复" in compressed


def test_extract_keywords_covers_ip_host_domain_user_ticket_policy():
    params = {
        "ip": "10.20.30.40",
        "asset": "PC-FIN-01",
        "domain": "corp.example.com",
        "username": "zhang.san",
        "ticket_id": "T-2026-001",
        "comment": "针对策略 POL-FW-01 操作，目标 host=db-primary.corp",
    }
    terms = env_mod.extract_keywords(params)
    for expected in ("10.20.30.40", "pc-fin-01", "corp.example.com", "zhang.san", "t-2026-001", "pol-fw-01"):
        assert expected in terms, (expected, terms)


# --------------------------------------------------------------------------
# 环境 CRUD 与统计
# --------------------------------------------------------------------------

def test_environment_crud_and_stats(world):
    db, svc, info = world
    env = svc.create_environment("办公网", "办公网段 10.10.20.0/24，终端 PC-FIN-01。")
    assert env["id"] and env["enabled"] is True
    with pytest.raises(ValueError):
        svc.create_environment("办公网", "重复名称")
    with pytest.raises(ValueError):
        svc.create_environment("空提示词", "   ")

    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"], info["apps"]["fw"]])
    _seed_memory(db, env["id"], info["apps"]["cmdb"], "check_ip", '{"ip":"10.10.20.5"}', '{"owner":"finance"}')
    stats = svc.environment_stats(env["id"])
    assert stats["token_count"] == 1
    assert stats["app_count"] == 2
    assert stats["memory_count"] == 1
    assert stats["recent_memory_count"] == 1
    assert stats["context_tokens"] >= stats["prompt_tokens"] > 0

    updated = svc.update_environment(env["id"], prompt="新的提示词", clear_memories=True)
    assert updated["memory_cleared"] == 1
    assert svc.environment_stats(env["id"])["memory_count"] == 0

    assert svc.delete_environment(env["id"]) is True
    assert svc.get_environment(env["id"]) is None
    session = db.get_session()
    assert session.query(Token).filter_by(id=token_id).first().environment_id is None
    session.close()


# --------------------------------------------------------------------------
# 记忆写回策略
# --------------------------------------------------------------------------

def test_classify_response_rules():
    assert EnvironmentService.classify_response({"success": True, "ip": "1.2.3.4"}) == "success"
    assert EnvironmentService.classify_response({"success": False, "message": "核心资产，拒绝封禁"}) == "rejected"
    assert EnvironmentService.classify_response({"result": "denied by policy"}) == "rejected"
    assert EnvironmentService.classify_response({"error": "Invalid token", "code": 401}) is None
    assert EnvironmentService.classify_response({"error": "Missing required parameter", "code": 400}) is None
    assert EnvironmentService.classify_response({"success": False, "error": "AI generation failed", "code": 500}) is None
    assert EnvironmentService.classify_response({"code": 500, "message": "model timeout"}) is None
    # 实测：业务拒绝可能带 4xx 但无 error 字段，应记为 rejected 而不是丢弃
    assert EnvironmentService.classify_response(
        {"code": 403, "success": False, "message": "封禁被拒绝：核心数据库", "data": {"status": "未执行"}}
    ) == "rejected"
    assert EnvironmentService.classify_response(
        {"code": 403, "message": "block_ip operation rejected: target address is protected"}
    ) == "rejected"
    assert EnvironmentService.classify_response({"code": 404, "message": "not found"}) is None
    assert EnvironmentService.classify_response("not a dict") is None


def test_record_memory_policy_and_status(world):
    db, svc, info = world
    env = svc.create_environment("办公网", "背景说明：" + "网段 10.10.20.0/24。" * 3)
    token_info = {"id": 1, "environment_id": env["id"]}

    class App:
        id = info["apps"]["fw"]

    ok_id = svc.record_memory(token_info, App(), "block_ip", {"ip": "10.10.20.5", "password": "x"},
                              {"success": True, "rule": "R-1"})
    assert ok_id is not None
    rejected_id = svc.record_memory(token_info, App(), "block_ip", {"ip": "10.10.20.6"},
                                    {"success": False, "message": "核心资产，拒绝封禁"})
    assert rejected_id is not None
    assert svc.record_memory(token_info, App(), "block_ip", {"ip": "10.10.20.7"},
                             {"error": "AI generation failed", "code": 500}) is None
    assert svc.record_memory(token_info, App(), "block_ip", {"ip": "10.10.20.8"},
                             {"error": "Missing required parameter", "code": 400}) is None

    memories = svc.list_memories(env["id"])
    assert len(memories) == 2
    statuses = {m["id"]: m["status"] for m in memories}
    assert statuses[ok_id] == "success"
    assert statuses[rejected_id] == "rejected"
    stored = next(m for m in memories if m["id"] == ok_id)
    assert "x" not in stored["input"].replace("***", "")  # 已脱敏

    # 未绑定环境的 token 不写记忆
    assert svc.record_memory({"id": 2, "environment_id": None}, App(), "block_ip", {"ip": "1.1.1.1"},
                             {"success": True}) is None


def test_memory_upper_bound_prunes_oldest(world, monkeypatch):
    db, svc, info = world
    env = svc.create_environment("容量环境", "背景：" + "测试容量上限。" * 5)
    monkeypatch.setattr(env_mod, "MAX_MEMORIES_PER_ENV", 5)

    class App:
        id = info["apps"]["cmdb"]

    ids = [
        svc.record_memory({"id": 1, "environment_id": env["id"]}, App(), "check_ip", {"ip": f"10.0.0.{i}"},
                          {"success": True, "i": i})
        for i in range(8)
    ]
    memories = svc.list_memories(env["id"], limit=20)
    assert len(memories) == 5
    kept_ids = {m["id"] for m in memories}
    # 最新的 5 条保留，最旧的被清理
    assert kept_ids == set(ids[-5:])


# --------------------------------------------------------------------------
# 上下文组装：预算 / 隔离 / 权限 / 相关性
# --------------------------------------------------------------------------

def test_context_order_and_isolation(world):
    db, svc, info = world
    env_a = svc.create_environment("环境A", "网段 10.20.30.0/24，终端命名 PC-A-01。")
    env_b = svc.create_environment("环境B", "网段 172.16.0.0/16，云主机命名 i-abc。")
    _seed_memory(db, env_a["id"], info["apps"]["cmdb"], "check_ip", '{"ip":"10.20.30.9"}', '{"host":"PC-A-01"}')
    token_a = _bind_token(db, info["user_id"], env_a["id"], [info["apps"]["cmdb"], info["apps"]["fw"]], "A")
    token_b = _bind_token(db, info["user_id"], env_b["id"], [info["apps"]["cmdb"], info["apps"]["fw"]], "B")

    ctx_a = svc.build_environment_context({"id": token_a, "environment_id": env_a["id"]}, None, "check_ip", {"ip": "10.20.30.9"})
    ctx_b = svc.build_environment_context({"id": token_b, "environment_id": env_b["id"]}, None, "check_ip", {"ip": "10.20.30.9"})

    assert "系统级模拟要求" in ctx_a["prefix"]
    order = [ctx_a["prefix"].index(x) for x in ("# 系统级模拟要求", "# 环境定义", "# 环境共享记忆", "# 环境公共原则")]
    assert order == sorted(order)
    assert "环境名称：环境A" in ctx_a["prefix"]
    assert "PC-A-01" in ctx_a["prefix"] and ctx_a["memory_count"] == 1
    # 环境隔离：环境 B 看不到环境 A 的记忆与提示词
    assert "PC-A-01" not in ctx_b["prefix"]
    assert "环境B" in ctx_b["prefix"] and ctx_b["memory_count"] == 0


def test_token_app_permission_filters_history(world):
    db, svc, info = world
    env = svc.create_environment("权限环境", "统一环境背景：" + "业务统一。" * 5)
    _seed_memory(db, env["id"], info["apps"]["cmdb"], "check_ip", '{"ip":"10.0.0.1"}', '{"owner":"finance"}')
    _seed_memory(db, env["id"], info["apps"]["fw"], "block_ip", '{"ip":"10.0.0.1"}', '{"rule":"blocked"}')
    # 该 Token 只授权 cmdb，不授权 fw
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"]], "仅cmdb")
    ctx = svc.build_environment_context({"id": token_id, "environment_id": env["id"]}, None, "check_ip", {"ip": "10.0.0.1"})
    assert "owner" in ctx["prefix"]
    assert '"rule":"blocked"' not in ctx["prefix"]


def test_relevance_keeps_related_and_dedupes(world):
    db, svc, info = world
    env = svc.create_environment("相关性", "相关性测试背景：" + "说明文字。" * 8)
    # 20 条无关旧记忆 + 1 条很早但命中 IP 的相关记忆
    for i in range(20):
        _seed_memory(db, env["id"], info["apps"]["cmdb"], "check_ip",
                     json.dumps({"ip": f"192.168.1.{i}", "note": "filler " * 20}),
                     json.dumps({"owner": f"team-{i}", "note": "filler " * 20}))
    old_related = _seed_memory(db, env["id"], info["apps"]["fw"], "block_ip",
                               '{"ip":"10.99.8.7"}', '{"rule":"POL-99","blocked":true}')
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"], info["apps"]["fw"]], "rel")
    ctx = svc.build_environment_context({"id": token_id, "environment_id": env["id"]}, None, "block_ip",
                                        {"ip": "10.99.8.7"})
    assert "10.99.8.7" in ctx["prefix"]
    assert ctx["prefix"].count("10.99.8.7") >= 1
    assert f"#{old_related}" not in ctx["prefix"]  # 渲染里不带 id，但内容必须出现
    # 最近 10 条 + 相关 1 条，去重后不超过 11
    assert ctx["memory_count"] <= env_mod.RECENT_MEMORY_LIMIT + env_mod.RELEVANT_MEMORY_LIMIT
    assert ctx["budget_tokens"] <= env_mod.HISTORY_TOKEN_BUDGET


def test_context_budget_caps_long_history(world):
    db, svc, info = world
    env = svc.create_environment("预算环境", "预算测试背景：" + "说明。" * 20)
    big = "x" * 1800
    for i in range(40):
        _seed_memory(db, env["id"], info["apps"]["cmdb"], "check_ip",
                     json.dumps({"ip": f"10.1.0.{i}", "blob": big}),
                     json.dumps({"result": big}))
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"]], "budget")
    ctx = svc.build_environment_context({"id": token_id, "environment_id": env["id"]}, None, "check_ip",
                                        {"ip": "10.1.0.1"})
    assert ctx["memory_count"] >= 1
    assert ctx["memory_tokens"] <= ctx["budget_tokens"] <= env_mod.HISTORY_TOKEN_BUDGET
    # 历史部分不超过预算；单条记忆被压到约 500 Token 以内
    assert "…（已截断）" in ctx["prefix"]


def test_history_budget_scales_with_model_window():
    assert EnvironmentService.history_budget(128000) == env_mod.HISTORY_TOKEN_BUDGET
    small = EnvironmentService.history_budget(8192)
    assert 1200 <= small < env_mod.HISTORY_TOKEN_BUDGET


def test_env_prompt_over_limit_is_truncated_with_marker(world):
    db, svc, info = world
    long_prompt = "背景描述。" * 1200  # > 2000 tokens
    env = svc.create_environment("长提示词", long_prompt)
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"]], "long")
    ctx = svc.build_environment_context({"id": token_id, "environment_id": env["id"]}, None, "check_ip", {"ip": "1.1.1.1"})
    assert ctx["prompt_truncated"] is True
    assert ctx["prompt_tokens"] <= env_mod.ENV_PROMPT_TOKEN_LIMIT + 10
    assert env_mod.TRUNCATION_MARKER in ctx["prefix"]


def test_disabled_environment_or_unbound_token_returns_no_context(world):
    db, svc, info = world
    env = svc.create_environment("禁用环境", "禁用环境背景：" + "x" * 20)
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"]], "disabled")
    svc.update_environment(env["id"], enabled=False)
    assert svc.build_environment_context({"id": token_id, "environment_id": env["id"]}, None, "check_ip", {}) is None
    # 未绑定
    assert svc.build_environment_context({"id": info["token_unbound"], "environment_id": None}, None, "check_ip", {}) is None


def test_delete_single_memory_and_clear(world):
    db, svc, info = world
    env = svc.create_environment("清理环境", "清理测试背景：" + "说明。" * 10)
    m1 = _seed_memory(db, env["id"], info["apps"]["cmdb"], "check_ip", '{"ip":"1.1.1.1"}', '{"a":1}')
    m2 = _seed_memory(db, env["id"], info["apps"]["cmdb"], "check_ip", '{"ip":"2.2.2.2"}', '{"a":2}')
    assert svc.delete_memory(m1) is True
    assert [m["id"] for m in svc.list_memories(env["id"])] == [m2]
    assert svc.clear_memories(env["id"]) == 1
    assert svc.list_memories(env["id"]) == []


# --------------------------------------------------------------------------
# MCP 入口集成（桩 AI）
# --------------------------------------------------------------------------

class StubGenerator:
    enabled = True
    model = "stub-model"

    def __init__(self, responder=None):
        self.calls = []
        self.responder = responder or (lambda **kw: {"success": True, "echo_ip": kw["parameters"].get("ip")})

    def generate_response(self, app_info, action, parameters, action_def=None, environment_context=None):
        self.calls.append({"app": app_info, "action": action, "params": parameters,
                           "environment_context": environment_context})
        return self.responder(app_info=app_info, action=action, parameters=parameters,
                              action_def=action_def, environment_context=environment_context)


@pytest.fixture()
def engine(world, monkeypatch):
    import mcp_server

    db, svc, info = world
    eng = mcp_server.SimulatorEngine()
    eng.db = db
    stub = StubGenerator()
    monkeypatch.setattr(mcp_server, "ai_generator", stub)
    monkeypatch.setattr(mcp_server, "environment_service", svc)
    return eng, stub, svc, db, info


def test_process_request_bound_token_injects_context_and_records_memory(engine, world):
    eng, stub, svc, db, info = engine
    env = svc.create_environment("三应用统一背景", "网段 10.30.0.0/24，终端 PC-IT-01，核心资产不可封禁。")
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"], info["apps"]["ti"], info["apps"]["fw"]])
    session = db.get_session()
    token_str = session.query(Token).filter_by(id=token_id).first().token
    session.close()

    first = eng.process_request("Firewall", "usg", "block_ip", {"ip": "10.30.0.5"}, token_str)
    assert first["success"] is True
    assert stub.calls[0]["environment_context"] is not None
    assert "# 环境定义" in stub.calls[0]["environment_context"]["prefix"]

    # 第二次调用：环境共享记忆里已包含第一次的调用事实
    eng.process_request("IT", "cmdb", "check_ip", {"ip": "10.30.0.5"}, token_str)
    ctx2 = stub.calls[1]["environment_context"]
    assert ctx2["memory_count"] >= 1
    assert "10.30.0.5" in ctx2["prefix"]
    assert "usg" in ctx2["prefix"] or "防火墙" in ctx2["prefix"]

    memories = svc.list_memories(env["id"])
    assert len(memories) == 2


def test_process_request_unbound_token_unchanged(engine, world):
    eng, stub, svc, db, info = engine
    env = svc.create_environment("无关环境", "环境背景：" + "说明。" * 10)
    _seed_memory(db, env["id"], info["apps"]["fw"], "block_ip", '{"ip":"10.30.0.5"}', '{"success":true}')
    session = db.get_session()
    token_str = session.query(Token).filter_by(id=info["token_unbound"]).first().token
    session.close()

    result = eng.process_request("Firewall", "usg", "block_ip", {"ip": "10.30.0.5"}, token_str)
    assert result == {"success": True, "echo_ip": "10.30.0.5"}
    assert stub.calls[0]["environment_context"] is None
    # 未绑定 Token 调用不会写入任何环境记忆
    assert svc.list_memories(env["id"]) and len(svc.list_memories(env["id"])) == 1


def test_memory_write_failure_does_not_fail_call(engine, world, monkeypatch):
    eng, stub, svc, db, info = engine
    env = svc.create_environment("写回失败环境", "环境背景：" + "说明。" * 10)
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["fw"]])
    session = db.get_session()
    token_str = session.query(Token).filter_by(id=token_id).first().token
    session.close()

    def boom(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(svc, "record_memory", boom)
    result = eng.process_request("Firewall", "usg", "block_ip", {"ip": "10.30.0.9"}, token_str)
    assert result["success"] is True and result["echo_ip"] == "10.30.0.9"


def test_ai_disabled_bound_token_returns_note_and_no_memory(world, monkeypatch):
    import mcp_server

    db, svc, info = world
    env = svc.create_environment("未启用AI环境", "环境背景：" + "说明。" * 10)
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["fw"]])
    session = db.get_session()
    token_str = session.query(Token).filter_by(id=token_id).first().token
    session.close()

    class DisabledGen:
        enabled = False
        model = None

        def generate_response(self, app_info, action, parameters, action_def=None, environment_context=None):
            # 模拟 ai_generator 的未启用分支行为
            data = {"success": True, "app": app_info["display_name"], "action": action, "data": parameters}
            if environment_context:
                data["environment_name"] = environment_context["environment_name"]
                data["environment_note"] = "未启用 AI 大模型，当前返回通用默认模拟结果；环境提示词与共享记忆未生效。"
            return data

    eng = mcp_server.SimulatorEngine()
    eng.db = db
    monkeypatch.setattr(mcp_server, "ai_generator", DisabledGen())
    monkeypatch.setattr(mcp_server, "environment_service", svc)
    result = eng.process_request("Firewall", "usg", "block_ip", {"ip": "10.30.0.11"}, token_str)
    assert "environment_note" in result and "未启用" in result["environment_note"]
    assert svc.list_memories(env["id"]) == []


# --------------------------------------------------------------------------
# ai_generator 提示词注入（桩 OpenAI 客户端）
# --------------------------------------------------------------------------

def test_ai_generator_prepends_environment_block_in_order(world, monkeypatch):
    import ai_generator as ai_mod

    db, svc, info = world
    env = svc.create_environment("注入顺序环境", "环境提示词：网段 10.50.0.0/24，主机 PC-X-01。")
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"]], "inject")
    ctx = svc.build_environment_context({"id": token_id, "environment_id": env["id"]}, None, "check_ip",
                                        {"ip": "10.50.0.3"})

    captured = {}

    class FakeCompletions:
        def create(self, **kwargs):
            captured["messages"] = kwargs["messages"]

            class Msg:
                content = '{"success": true, "host": "PC-X-01"}'
                reasoning_content = None

            class Choice:
                message = Msg()

            class Resp:
                choices = [Choice()]
                usage = None

            return Resp()

    gen = ai_mod.AIResponseGenerator.__new__(ai_mod.AIResponseGenerator)
    gen.db_manager = db
    gen._config_id = None
    gen._config_updated_at = None
    gen.enabled = True
    gen.enable_thinking = False
    gen.use_stream = False
    gen.model = "stub"
    gen.client = type("C", (), {"chat": type("Chat", (), {"completions": FakeCompletions()})()})()

    result = gen.generate_response(
        {"category": "IT", "name": "cmdb", "display_name": "资产管理", "description": "", "ai_notes": ""},
        "check_ip", {"ip": "10.50.0.3"}, None, environment_context=ctx,
    )
    assert result["success"] is True
    prompt = captured["messages"][1]["content"]
    idx = [prompt.index(x) for x in ("# 系统级模拟要求", "环境名称：注入顺序环境", "# 环境共享记忆", "资产管理系统的模拟器")]
    assert idx == sorted(idx)


def test_ai_generator_unbound_has_no_environment_block(world):
    import ai_generator as ai_mod

    db, svc, info = world
    captured = {}

    class FakeCompletions:
        def create(self, **kwargs):
            captured["messages"] = kwargs["messages"]

            class Msg:
                content = '{"success": true}'
                reasoning_content = None

            class Choice:
                message = Msg()

            class Resp:
                choices = [Choice()]
                usage = None

            return Resp()

    gen = ai_mod.AIResponseGenerator.__new__(ai_mod.AIResponseGenerator)
    gen.db_manager = db
    gen._config_id = None
    gen._config_updated_at = None
    gen.enabled = True
    gen.enable_thinking = False
    gen.use_stream = False
    gen.model = "stub"
    gen.client = type("C", (), {"chat": type("Chat", (), {"completions": FakeCompletions()})()})()

    gen.generate_response(
        {"category": "IT", "name": "cmdb", "display_name": "资产管理", "description": "", "ai_notes": ""},
        "check_ip", {"ip": "10.50.0.3"}, None, environment_context=None,
    )
    prompt = captured["messages"][1]["content"]
    assert "# 系统级模拟要求" not in prompt and "# 环境定义" not in prompt
    assert "资产管理系统的模拟器" in prompt


# --------------------------------------------------------------------------
# Admin API 与页面的最小校验
# --------------------------------------------------------------------------

@pytest.fixture()
def admin_client(world, monkeypatch):
    import admin_server

    db, svc, info = world
    monkeypatch.setattr(admin_server, "db_manager", db)
    monkeypatch.setattr(admin_server, "environment_service", svc)
    original_db_manager = admin_server.db_manager
    # token 路由直接用 models.db_manager 的 session（get_session），替换为临时库
    import models as models_mod
    monkeypatch.setattr(models_mod, "db_manager", db)
    app = admin_server.app
    app.config["TESTING"] = True
    client = app.test_client()
    resp = client.post("/admin/api/login", json={"username": "admin", "password": "admin123"})
    # 测试库里的 admin 密码是占位符，改用会话直接登录
    if resp.status_code != 200:
        with client.session_transaction() as sess:
            sess["user_id"] = info["user_id"]
            sess["username"] = "admin"
            sess["is_admin"] = True
    return client, svc, db, info


def test_admin_environments_api_flow(admin_client):
    client, svc, db, info = admin_client
    created = client.post("/admin/api/environments", json={"name": "API环境", "prompt": "环境提示词：" + "说明。" * 10})
    assert created.status_code == 201, created.get_data(as_text=True)
    env = created.get_json()
    env_id = env["id"]

    listed = client.get("/admin/api/environments").get_json()
    assert any(e["id"] == env_id and "context_tokens" in e and "prompt_tokens" in e for e in listed)

    # Token 绑定环境
    tok = client.post("/admin/api/tokens", json={"name": "API绑定Token", "app_ids": [info["apps"]["fw"]], "environment_id": env_id})
    assert tok.status_code == 200, tok.get_data(as_text=True)
    tokens = client.get("/admin/api/tokens").get_json()
    bound = next(t for t in tokens if t["id"] == tok.get_json()["id"])
    assert bound["environment_id"] == env_id and bound["environment_name"] == "API环境"

    # 通过服务写入一条记忆，再验证列表/删除/清空接口
    _seed_memory(db, env_id, info["apps"]["fw"], "block_ip", '{"ip":"10.0.0.1"}', '{"success":true}')
    _seed_memory(db, env_id, info["apps"]["fw"], "block_ip", '{"ip":"10.0.0.2"}', '{"success":true}')
    memories = client.get(f"/admin/api/environments/{env_id}/memories").get_json()
    assert len(memories) == 2
    first_id = memories[0]["id"]
    deleted = client.delete(f"/admin/api/environments/{env_id}/memories/{first_id}")
    assert deleted.status_code == 200
    assert len(client.get(f"/admin/api/environments/{env_id}/memories").get_json()) == 1

    updated = client.put(f"/admin/api/environments/{env_id}", json={"prompt": "新的提示词内容：" + "更新。" * 20})
    data = updated.get_json()
    assert updated.status_code == 200 and data["prompt"].startswith("新的提示词内容")

    cleared = client.delete(f"/admin/api/environments/{env_id}/memories")
    assert cleared.get_json()["cleared"] == 1

    examples = client.get("/admin/api/environments/examples").get_json()
    assert len(examples) >= 5 and any(e["key"] == "blank" for e in examples)

    deleted_env = client.delete(f"/admin/api/environments/{env_id}")
    assert deleted_env.status_code == 200
    assert client.get(f"/admin/api/environments/{env_id}").status_code == 404


def test_admin_pages_render(admin_client):
    client, svc, db, info = admin_client
    for path in ("/admin/environments", "/admin/tokens", "/admin/playground"):
        resp = client.get(path)
        assert resp.status_code == 200, path
    html = client.get("/admin/environments").get_data(as_text=True)
    assert "创建模拟环境" in html and "环境提示词" in html
    nav = client.get("/admin/").get_data(as_text=True)
    assert "模拟环境" in nav


def test_old_token_table_migrates_environment_column(tmp_path):
    """旧库（无 environment_id 列）打开后自动补列，validate_token 仍可用"""
    import sqlite3

    db_path = tmp_path / "old.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, password_hash TEXT, is_admin BOOLEAN,
                            created_at DATETIME, updated_at DATETIME);
        CREATE TABLE tokens (id INTEGER PRIMARY KEY, token TEXT, name TEXT, user_id INTEGER, enabled BOOLEAN,
                             created_at DATETIME, last_used DATETIME);
        INSERT INTO users (id, username, password_hash, is_admin) VALUES (1, 'admin', 'x', 1);
        INSERT INTO tokens (id, token, name, user_id, enabled) VALUES (1, 'legacy-token', '旧Token', 1, 1);
        """
    )
    conn.commit()
    conn.close()

    db = DatabaseManager(f"sqlite:///{db_path}")
    info = db.validate_token("legacy-token")
    assert info is not None
    assert info["environment_id"] is None
    db.engine.dispose()
