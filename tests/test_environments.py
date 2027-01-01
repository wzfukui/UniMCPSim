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
from auth_utils import hash_password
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
    user = User(username="admin", password_hash=hash_password("fixture-login"), is_admin=True)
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


def _request_objects(db, token_id, product="cmdb"):
    with db.get_session() as session:
        credential = session.get(Token, token_id).token
    category = "Firewall" if product == "usg" else "IT"
    identity, app, allowed = db.resolve_request(credential, category, product)
    assert allowed
    return identity, app


def _form(db, token_id=None, **data):
    """模拟打开表单时取得的身份。"""
    with db.get_session() as session:
        if token_id is not None:
            data["token_uid"] = session.get(Token, token_id).uid
        data["app_uids"] = {str(a.id): a.uid for a in session.query(Application)
                            if a.id in data.get("app_ids", [])}
        if data.get("environment_id"):
            env = session.get(Environment, data["environment_id"])
            if env:
                data["environment_uid"] = env.uid
    return data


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
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["fw"]], "写回策略Token")
    token_info = {"id": token_id, "environment_id": env["id"]}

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
    assert svc.record_memory({"id": info["token_unbound"], "environment_id": None}, App(), "block_ip",
                             {"ip": "1.1.1.1"}, {"success": True}) is None


def test_memory_upper_bound_prunes_oldest(world, monkeypatch):
    db, svc, info = world
    env = svc.create_environment("容量环境", "背景：" + "测试容量上限。" * 5)
    monkeypatch.setattr(env_mod, "MAX_MEMORIES_PER_ENV", 5)
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"]], "容量Token")

    class App:
        id = info["apps"]["cmdb"]

    ids = [
        svc.record_memory({"id": token_id, "environment_id": env["id"]}, App(), "check_ip", {"ip": f"10.0.0.{i}"},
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

    ctx_a = svc.build_environment_context(*_request_objects(db, token_a), "check_ip", {"ip": "10.20.30.9"})
    ctx_b = svc.build_environment_context(*_request_objects(db, token_b), "check_ip", {"ip": "10.20.30.9"})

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
    ctx = svc.build_environment_context(*_request_objects(db, token_id), "check_ip", {"ip": "10.0.0.1"})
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
    ctx = svc.build_environment_context(*_request_objects(db, token_id, "usg"), "block_ip",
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
    ctx = svc.build_environment_context(*_request_objects(db, token_id), "check_ip",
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
    ctx = svc.build_environment_context(*_request_objects(db, token_id), "check_ip", {"ip": "1.1.1.1"})
    assert ctx["prompt_truncated"] is True
    assert ctx["prompt_tokens"] <= env_mod.ENV_PROMPT_TOKEN_LIMIT + 10
    assert env_mod.TRUNCATION_MARKER in ctx["prefix"]


def test_disabled_environment_or_unbound_token_returns_no_context(world):
    db, svc, info = world
    env = svc.create_environment("禁用环境", "禁用环境背景：" + "x" * 20)
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"]], "disabled")
    svc.update_environment(env["id"], enabled=False)
    assert svc.build_environment_context(*_request_objects(db, token_id), "check_ip", {}) is None
    # 未绑定
    assert svc.build_environment_context({"id": info["token_unbound"], "environment_id": None}, None, "check_ip", {}) is None


def test_delete_single_memory_and_clear(world):
    db, svc, info = world
    env = svc.create_environment("清理环境", "清理测试背景：" + "说明。" * 10)
    m1 = _seed_memory(db, env["id"], info["apps"]["cmdb"], "check_ip", '{"ip":"1.1.1.1"}', '{"a":1}')
    m2 = _seed_memory(db, env["id"], info["apps"]["cmdb"], "check_ip", '{"ip":"2.2.2.2"}', '{"a":2}')
    assert svc.delete_memory(env["id"], m1) is True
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
    ctx = svc.build_environment_context(*_request_objects(db, token_id), "check_ip",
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
    # token 路由直接用 models.db_manager 的 session（get_session），替换为临时库
    import models as models_mod
    monkeypatch.setattr(models_mod, "db_manager", db)
    app = admin_server.app
    app.config["TESTING"] = True
    client = app.test_client()
    resp = client.post("/admin/api/login", json={"username": "admin", "password": "fixture-login"})
    assert resp.status_code == 200 and resp.get_json()["success"]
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
    tok = client.post("/admin/api/tokens", json=_form(db, name="API绑定Token", app_ids=[info["apps"]["fw"]], environment_id=env_id))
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


# --------------------------------------------------------------------------
# 评审阻塞项回归（B1~B4）
# --------------------------------------------------------------------------

def test_b1_delete_memory_is_scoped_to_environment(world):
    """B1：单条记忆删除必须同时匹配环境 ID 与记忆 ID"""
    db, svc, info = world
    env_a = svc.create_environment("环境甲", "背景甲：" + "说明。" * 10)
    env_b = svc.create_environment("环境乙", "背景乙：" + "说明。" * 10)
    mem_b = _seed_memory(db, env_b["id"], info["apps"]["fw"], "block_ip", '{"ip":"10.1.1.1"}', '{"ok":true}')
    # 用环境 A 的身份删环境 B 的记忆：不允许
    assert svc.delete_memory(env_a["id"], mem_b) is False
    assert len(svc.list_memories(env_b["id"])) == 1
    # 正确环境 + 记忆 ID 才能删除
    assert svc.delete_memory(env_b["id"], mem_b) is True
    assert svc.list_memories(env_b["id"]) == []


def test_b1_admin_delete_memory_scoped_returns_404_for_other_env(admin_client):
    client, svc, db, info = admin_client
    e1 = client.post("/admin/api/environments", json={"name": "B1环境A", "prompt": "背景A：" + "说明。" * 10}).get_json()
    e2 = client.post("/admin/api/environments", json={"name": "B1环境B", "prompt": "背景B：" + "说明。" * 10}).get_json()
    mid = _seed_memory(db, e2["id"], info["apps"]["fw"], "block_ip", '{"ip":"10.1.1.2"}', '{"ok":true}')
    wrong = client.delete(f"/admin/api/environments/{e1['id']}/memories/{mid}")
    assert wrong.status_code == 404
    assert len(svc.list_memories(e2["id"])) == 1
    right = client.delete(f"/admin/api/environments/{e2['id']}/memories/{mid}")
    assert right.status_code == 200
    assert svc.list_memories(e2["id"]) == []


def test_b2_disabled_application_history_and_write_are_excluded(world):
    """B2：应用禁用后，其历史记忆不再进入上下文，也不接受新写回"""
    db, svc, info = world
    env = svc.create_environment("禁用应用环境", "统一背景：" + "说明。" * 10)
    _seed_memory(db, env["id"], info["apps"]["cmdb"], "check_ip", '{"ip":"10.2.2.2"}', '{"owner":"finance"}')
    _seed_memory(db, env["id"], info["apps"]["fw"], "block_ip", '{"ip":"10.2.2.2"}', '{"rule":"fw-blocked"}')
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"], info["apps"]["fw"]], "双授权")

    session = db.get_session()
    session.query(Application).filter_by(id=info["apps"]["fw"]).update({Application.enabled: False})
    session.commit()
    session.close()

    ctx = svc.build_environment_context(*_request_objects(db, token_id), "check_ip", {"ip": "10.2.2.2"})
    assert "finance" in ctx["prefix"]
    assert "fw-blocked" not in ctx["prefix"]

    class App:
        id = info["apps"]["fw"]

    # 禁用应用的调用（若在途）不能写入记忆
    assert svc.record_memory({"id": token_id, "environment_id": env["id"]}, App(), "block_ip",
                             {"ip": "10.2.2.3"}, {"success": True}) is None


def test_b2_deleted_application_memories_cleaned_and_id_reuse_safe(admin_client):
    """B2：删除应用同事务清理关联记忆；ID 复用后旧记忆不会归入新应用；在途调用不能重建关联"""
    client, svc, db, info = admin_client
    env = client.post("/admin/api/environments", json={"name": "删应用环境", "prompt": "统一背景：" + "说明。" * 10}).get_json()
    fw_id = info["apps"]["fw"]
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"], fw_id], "删应用Token")
    _seed_memory(db, env["id"], fw_id, "block_ip", '{"ip":"10.3.3.3"}', '{"rule":"old-app-blocked"}')
    assert len(svc.list_memories(env["id"])) == 1

    resp = client.delete(f"/admin/api/apps/{fw_id}")
    assert resp.status_code == 200
    assert resp.get_json().get("environment_memories_cleared", 0) >= 1
    assert svc.list_memories(env["id"]) == []

    # 新建应用：SQLite 可能复用被删的最大整数主键
    session = db.get_session()
    new_app = Application(name="usg_reborn", category="Firewall", display_name="新防火墙", enabled=True, template={"actions": []})
    session.add(new_app)
    session.flush()
    new_id = new_app.id
    session.commit()
    session.close()
    assert new_id == fw_id  # 复用了同一个整数 ID

    ctx = svc.build_environment_context(*_request_objects(db, token_id), "check_ip", {"ip": "10.3.3.3"})
    assert "old-app-blocked" not in ctx["prefix"]

    class InFlightApp:
        id = fw_id

    # 在途调用不能给已删/未授权的应用重建记忆（即使旧 ID 已被新应用复用）
    assert svc.record_memory({"id": token_id, "environment_id": env["id"]}, InFlightApp(), "block_ip",
                             {"ip": "10.3.3.4"}, {"success": True}) is None
    assert svc.list_memories(env["id"]) == []


def test_b2_permission_removed_history_filtered(world):
    """B2：授权关系取消后，历史不再进入该 Token 的上下文，也不能再写回"""
    db, svc, info = world
    env = svc.create_environment("撤权环境", "统一背景：" + "说明。" * 10)
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"], info["apps"]["fw"]], "撤权Token")
    _seed_memory(db, env["id"], info["apps"]["fw"], "block_ip", '{"ip":"10.5.5.5"}', '{"rule":"fw-rule-only"}')

    session = db.get_session()
    session.query(AppPermission).filter_by(token_id=token_id, application_id=info["apps"]["fw"]).delete()
    session.commit()
    session.close()

    ctx = svc.build_environment_context(*_request_objects(db, token_id), "check_ip", {"ip": "10.5.5.5"})
    assert "fw-rule-only" not in ctx["prefix"]

    class App:
        id = info["apps"]["fw"]

    assert svc.record_memory({"id": token_id, "environment_id": env["id"]}, App(), "block_ip",
                             {"ip": "10.5.5.6"}, {"success": True}) is None


def test_b3_inflight_write_discarded_after_clear_prompt_change_and_recreate(world):
    """B3：清空记忆 / 修改提示词 / 删除重建后，旧上下文持有的版本写回被丢弃"""
    db, svc, info = world
    env = svc.create_environment("在途环境", "背景：" + "说明。" * 10)
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["fw"]], "在途Token")
    ti = {"id": token_id, "environment_id": env["id"]}

    class App:
        id = info["apps"]["fw"]

    # 正常路径：版本未变时写回成功
    ctx0 = svc.build_environment_context(*_request_objects(db, token_id, "usg"), "block_ip", {"ip": "10.4.4.4"})
    assert ctx0["environment_uid"] == env["uid"] and ctx0["environment_version"] == 1
    assert svc.record_memory(ti, App(), "block_ip", {"ip": "10.4.4.4"}, {"success": True}, env_identity=ctx0) is not None

    # 1) 清空记忆：版本递增，旧上下文写回丢弃
    svc.clear_memories(env["id"])
    assert svc.get_environment(env["id"])["version"] == 2
    assert svc.record_memory(ti, App(), "block_ip", {"ip": "10.4.4.5"}, {"success": True}, env_identity=ctx0) is None
    assert svc.list_memories(env["id"]) == []

    # 2) 修改提示词（未勾选清空）：版本递增，旧上下文写回丢弃
    ctx1 = svc.build_environment_context(*_request_objects(db, token_id, "usg"), "block_ip", {"ip": "10.4.4.6"})
    svc.update_environment(env["id"], prompt="新背景：" + "新说明。" * 10)
    assert svc.record_memory(ti, App(), "block_ip", {"ip": "10.4.4.6"}, {"success": True}, env_identity=ctx1) is None
    assert svc.list_memories(env["id"]) == []

    # 3) 删除后重建同名环境（ID 复用）：uid 变化，旧上下文写回丢弃
    ctx2 = svc.build_environment_context(*_request_objects(db, token_id, "usg"), "block_ip", {"ip": "10.4.4.7"})
    old_id = env["id"]
    old_uid = env["uid"]
    assert svc.delete_environment(env["id"]) is True
    recreated = svc.create_environment("在途环境", "重建背景：" + "说明。" * 10)
    # 删除后 Token 绑定被解除；重新绑定到新环境（即使整数 ID 相同）
    session = db.get_session()
    session.query(Token).filter_by(id=token_id).update({Token.environment_id: recreated["id"]})
    session.commit()
    session.close()
    assert recreated["uid"] != old_uid
    ti2 = {"id": token_id, "environment_id": recreated["id"]}
    assert svc.record_memory(ti2, App(), "block_ip", {"ip": "10.4.4.7"}, {"success": True}, env_identity=ctx2) is None
    assert svc.list_memories(recreated["id"]) == []
    # 新上下文（新 uid/version）写回成功
    ctx3 = svc.build_environment_context(*_request_objects(db, token_id, "usg"), "block_ip", {"ip": "10.4.4.8"})
    assert svc.record_memory(ti2, App(), "block_ip", {"ip": "10.4.4.8"}, {"success": True}, env_identity=ctx3) is not None
    assert len(svc.list_memories(recreated["id"])) == 1
    assert recreated["id"] == old_id  # SQLite 复用了整数 ID
    assert recreated["uid"] != old_uid  # 但 uid 不同，串号被身份校验拦住


def test_b3_inflight_write_discarded_on_token_rebind(world):
    """B3：组装上下文与写回之间 Token 改绑到别的环境，写回丢弃"""
    db, svc, info = world
    env_a = svc.create_environment("改绑甲", "背景甲：" + "说明。" * 10)
    env_b = svc.create_environment("改绑乙", "背景乙：" + "说明。" * 10)
    token_id = _bind_token(db, info["user_id"], env_a["id"], [info["apps"]["fw"]], "改绑Token")
    ti = {"id": token_id, "environment_id": env_a["id"]}
    ctx = svc.build_environment_context(*_request_objects(db, token_id, "usg"), "block_ip", {"ip": "10.6.6.6"})

    session = db.get_session()
    session.query(Token).filter_by(id=token_id).update({Token.environment_id: env_b["id"]})
    session.commit()
    session.close()

    class App:
        id = info["apps"]["fw"]

    assert svc.record_memory(ti, App(), "block_ip", {"ip": "10.6.6.6"}, {"success": True}, env_identity=ctx) is None
    assert svc.list_memories(env_a["id"]) == []
    assert svc.list_memories(env_b["id"]) == []


def test_b3_mcp_process_request_passes_env_identity(world, monkeypatch):
    """B3：process_request 组装上下文后把 uid/version 传给写回"""
    import mcp_server

    db, svc, info = world
    env = svc.create_environment("身份传递环境", "背景：" + "说明。" * 10)
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["fw"]], "身份令牌")
    session = db.get_session()
    token_str = session.query(Token).filter_by(id=token_id).first().token
    session.close()
    recorded = {}

    class Stub:
        enabled = True
        model = "stub"

        def generate_response(self, app_info, action, parameters, action_def=None, environment_context=None):
            recorded["ctx"] = environment_context
            return {"success": True, "ip": parameters.get("ip")}

    monkeypatch.setattr(mcp_server, "ai_generator", Stub())
    monkeypatch.setattr(mcp_server, "environment_service", svc)
    eng = mcp_server.SimulatorEngine()
    eng.db = db
    eng.process_request("Firewall", "usg", "block_ip", {"ip": "10.7.7.7"}, token_str)
    assert recorded["ctx"]["environment_uid"] == env["uid"]
    memories = svc.list_memories(env["id"])
    assert len(memories) == 1
    assert memories[0]["application_id"] == info["apps"]["fw"]


def test_b4_token_permissions_and_environment_binding_are_atomic(admin_client):
    """B4：绑定 + 授权同一次请求同一事务；非法环境不改任何数据；缺省环境字段保留原绑定"""
    client, svc, db, info = admin_client
    env = client.post("/admin/api/environments", json={"name": "B4环境", "prompt": "背景：" + "说明。" * 10}).get_json()
    env2 = client.post("/admin/api/environments", json={"name": "B4环境2", "prompt": "背景：" + "说明。" * 10}).get_json()
    tok = client.post("/admin/api/tokens", json=_form(db, name="B4Token", app_ids=[info["apps"]["cmdb"]])).get_json()["id"]

    def token_state():
        t = next(x for x in client.get("/admin/api/tokens").get_json() if x["id"] == tok)
        apps = client.get(f"/admin/api/tokens/{tok}/apps").get_json()
        return t["environment_id"], sorted(a["id"] for a in apps)

    # 一次 PUT 同时更新授权与环境绑定
    r = client.put(f"/admin/api/tokens/{tok}/apps", json=_form(db, tok, app_ids=[info["apps"]["fw"]], environment_id=env["id"]))
    assert r.status_code == 200
    assert token_state() == (env["id"], [info["apps"]["fw"]])

    # 非法 environment_id：400，且应用授权与环境绑定都保持不变（不会只改一半）
    r = client.put(f"/admin/api/tokens/{tok}/apps", json=_form(db, tok, app_ids=[info["apps"]["cmdb"]], environment_id=999999))
    assert r.status_code == 400
    assert token_state() == (env["id"], [info["apps"]["fw"]])

    # 非法 app_ids：400，且环境绑定保持不变
    r = client.put(f"/admin/api/tokens/{tok}/apps", json=_form(db, tok, app_ids=[999999], environment_id=env2["id"]))
    assert r.status_code == 400
    assert token_state() == (env["id"], [info["apps"]["fw"]])

    # 旧客户端不提交 environment_id：保留原绑定，只改授权
    r = client.put(f"/admin/api/tokens/{tok}/apps", json=_form(db, tok, app_ids=[info["apps"]["fw"], info["apps"]["cmdb"]]))
    assert r.status_code == 200
    assert token_state() == (env["id"], sorted([info["apps"]["fw"], info["apps"]["cmdb"]]))

    # 显式 null：解绑
    r = client.put(f"/admin/api/tokens/{tok}/apps", json=_form(db, tok, app_ids=[info["apps"]["fw"]], environment_id=None))
    assert r.status_code == 200
    assert token_state()[0] is None

    # 切到另一个环境
    r = client.put(f"/admin/api/tokens/{tok}/apps", json=_form(db, tok, app_ids=[info["apps"]["fw"]], environment_id=env2["id"]))
    assert r.status_code == 200
    assert token_state()[0] == env2["id"]


# --------------------------------------------------------------------------
# 复审 P1 回归（rc.5）
# --------------------------------------------------------------------------

def test_b2_app_recreated_same_id_and_reauthorized_inflight_still_discarded(admin_client):
    """B2 关键缺口：删除→同 ID 重建→重新授权给原 Token，在途旧调用仍必须被丢弃（应用 uid 校验）"""
    client, svc, db, info = admin_client
    env = client.post("/admin/api/environments", json={"name": "复用重授权环境", "prompt": "背景：" + "说明。" * 10}).get_json()
    fw_id = info["apps"]["fw"]
    token_id = _bind_token(db, info["user_id"], env["id"], [fw_id], "复用重授权Token")
    session = db.get_session()
    old_uid = session.query(Application).filter_by(id=fw_id).first().uid
    token_str = session.query(Token).filter_by(id=token_id).first().token
    session.close()
    token_info = {"id": token_id, "environment_id": env["id"], "token": token_str}
    ctx = svc.build_environment_context(*_request_objects(db, token_id, "usg"), "block_ip", {"ip": "10.8.8.8"})

    assert client.delete(f"/admin/api/apps/{fw_id}").status_code == 200
    # 重建应用（SQLite 复用同一整数 ID）并重新授权给原 Token
    session = db.get_session()
    new_app = Application(name="usg_v2", category="Firewall", display_name="新防火墙v2", enabled=True, template={"actions": []})
    session.add(new_app)
    session.flush()
    assert new_app.id == fw_id
    assert new_app.uid != old_uid
    session.add(AppPermission(token_id=token_id, application_id=new_app.id))
    session.commit()
    new_uid = new_app.uid
    session.close()

    class OldApp:
        id = fw_id

    # 旧应用 uid 的在途写回被丢弃（尽管当前有效授权集合包含这个整数 ID）
    assert svc.record_memory(token_info, OldApp(), "block_ip", {"ip": "10.8.8.8"},
                             {"success": True}, env_identity=ctx, app_uid=old_uid) is None
    assert svc.list_memories(env["id"]) == []

    # 新应用（新 uid、已授权）的调用可以正常写入
    saved = svc.record_memory(token_info, OldApp(), "block_ip", {"ip": "10.8.8.9"},
                              {"success": True}, env_identity=ctx, app_uid=new_uid)
    assert saved is not None
    assert len(svc.list_memories(env["id"])) == 1


def test_b2_token_recreated_same_id_discards_inflight(world):
    """B2：Token 删除重建后整数 ID 复用，旧调用按 token 字符串核对被丢弃"""
    db, svc, info = world
    env = svc.create_environment("Token复用环境", "背景：" + "说明。" * 10)
    session = db.get_session()
    old_token = Token(name="老Token", user_id=info["user_id"], environment_id=env["id"])
    session.add(old_token)
    session.flush()
    old_id, old_str = old_token.id, old_token.token
    session.add(AppPermission(token_id=old_token.id, application_id=info["apps"]["fw"]))
    session.commit()
    session.close()

    old_info = {"id": old_id, "environment_id": env["id"], "token": old_str}
    ctx = svc.build_environment_context(*_request_objects(db, old_id, "usg"), "block_ip", {"ip": "10.9.9.9"})

    # 删除旧 Token（权限随 ORM 级联删除），同环境新建一个 Token（SQLite 复用整数 ID、但 token 字符串不同）
    session = db.get_session()
    session.delete(session.query(Token).filter_by(id=old_id).first())
    session.commit()
    new_token = Token(name="新Token", user_id=info["user_id"], environment_id=env["id"])
    session.add(new_token)
    session.flush()
    assert new_token.id == old_id
    assert new_token.token != old_str
    session.add(AppPermission(token_id=new_token.id, application_id=info["apps"]["fw"]))
    session.commit()
    session.close()

    class App:
        id = info["apps"]["fw"]

    assert svc.record_memory(old_info, App(), "block_ip", {"ip": "10.9.9.9"},
                             {"success": True}, env_identity=ctx) is None
    assert svc.list_memories(env["id"]) == []


def test_b3_uid_change_alone_discards_write(world):
    """B3：仅 uid 变化（版本不变）也必须丢弃旧写回，独立证明 uid 校验生效"""
    db, svc, info = world
    env = svc.create_environment("UID独立证明", "背景：" + "说明。" * 10)
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["fw"]], "UIDToken")
    ti = {"id": token_id, "environment_id": env["id"]}
    ctx = svc.build_environment_context(*_request_objects(db, token_id, "usg"), "block_ip", {"ip": "10.11.11.11"})

    session = db.get_session()
    session.query(Environment).filter_by(id=env["id"]).update({Environment.uid: "some-other-uid"})
    session.commit()
    session.close()
    assert svc.get_environment(env["id"])["version"] == ctx["environment_version"]

    class App:
        id = info["apps"]["fw"]

    assert svc.record_memory(ti, App(), "block_ip", {"ip": "10.11.11.11"}, {"success": True}, env_identity=ctx) is None
    assert svc.list_memories(env["id"]) == []


def test_b3_clear_with_zero_memories_still_bumps_version(world):
    """B3：编辑接口请求清空但当前 0 条记忆时也必须递增版本"""
    db, svc, info = world
    env = svc.create_environment("零记忆清空", "背景：" + "说明。" * 10)
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["fw"]], "零记忆Token")
    ti = {"id": token_id, "environment_id": env["id"]}
    ctx = svc.build_environment_context(*_request_objects(db, token_id, "usg"), "block_ip", {"ip": "10.12.12.12"})
    assert svc.list_memories(env["id"]) == []

    updated = svc.update_environment(env["id"], prompt=env["prompt"], clear_memories=True)
    assert updated["memory_cleared"] == 0
    assert updated["version"] == ctx["environment_version"] + 1

    class App:
        id = info["apps"]["fw"]

    assert svc.record_memory(ti, App(), "block_ip", {"ip": "10.12.12.12"}, {"success": True}, env_identity=ctx) is None

    # 独立 clear 接口在 0 条记忆时同样递增
    v = svc.get_environment(env["id"])["version"]
    assert svc.clear_memories(env["id"]) == 0
    assert svc.get_environment(env["id"])["version"] == v + 1


def test_b3_process_request_passes_identity_and_app_uid(world, monkeypatch):
    """B3：process_request 组装后把 env 身份和 app uid 传给写回，且写回确用该身份"""
    import mcp_server

    db, svc, info = world
    env = svc.create_environment("身份传递验证", "背景：" + "说明。" * 10)
    token_id = _bind_token(db, info["user_id"], env["id"], [info["apps"]["fw"]], "身份验证Token")
    session = db.get_session()
    token_str = session.query(Token).filter_by(id=token_id).first().token
    app_row = session.query(Application).filter_by(id=info["apps"]["fw"]).first()
    app_uid = app_row.uid
    session.close()

    captured = {}
    original = svc.record_memory

    def spy(*args, **kwargs):
        captured.update(kwargs)
        return original(*args, **kwargs)

    class Stub:
        enabled = True
        model = "stub"

        def generate_response(self, app_info, action, parameters, action_def=None, environment_context=None):
            return {"success": True, "ip": parameters.get("ip")}

    monkeypatch.setattr(mcp_server, "ai_generator", Stub())
    monkeypatch.setattr(mcp_server, "environment_service", svc)
    monkeypatch.setattr(svc, "record_memory", spy)
    eng = mcp_server.SimulatorEngine()
    eng.db = db
    eng.process_request("Firewall", "usg", "block_ip", {"ip": "10.13.13.13"}, token_str)

    assert captured.get("env_identity") is not None
    assert captured["env_identity"]["environment_uid"] == env["uid"]
    assert captured["env_identity"]["environment_version"] == env["version"]
    assert captured.get("app_uid") == app_uid
    memories = svc.list_memories(env["id"])
    assert len(memories) == 1 and memories[0]["application_id"] == info["apps"]["fw"]


def test_b4_midwrite_failure_rolls_back_binding_and_permissions(admin_client):
    """B4：提交阶段失败时，环境绑定与授权一起回滚（不留半截数据）"""
    client, svc, db, info = admin_client
    env1 = client.post("/admin/api/environments", json={"name": "回滚环境1", "prompt": "背景1：" + "说明。" * 10}).get_json()
    env2 = client.post("/admin/api/environments", json={"name": "回滚环境2", "prompt": "背景2：" + "说明。" * 10}).get_json()
    tok = client.post("/admin/api/tokens", json=_form(
        db, name="回滚Token", app_ids=[info["apps"]["cmdb"]], environment_id=env1["id"])).get_json()["id"]

    def state():
        t = next(x for x in client.get("/admin/api/tokens").get_json() if x["id"] == tok)
        apps = client.get(f"/admin/api/tokens/{tok}/apps").get_json()
        return t["environment_id"], sorted(a["id"] for a in apps)

    assert state() == (env1["id"], [info["apps"]["cmdb"]])

    real_get = db.get_session

    attempts = []

    class FailingSession:
        def __init__(self, real):
            self._real = real

        def __getattr__(self, name):
            return getattr(self._real, name)

        def commit(self):
            self._real.flush()
            attempts.append(self._real.get(Token, tok).environment_id)
            raise RuntimeError("simulated commit failure")

    payload = _form(db, tok, app_ids=[info["apps"]["fw"]], environment_id=env2["id"])
    db.get_session = lambda: FailingSession(real_get())
    try:
        resp = client.put(f"/admin/api/tokens/{tok}/apps",
                          json=payload)
    finally:
        db.get_session = real_get

    assert attempts == [env2["id"]]
    assert resp.status_code == 400
    assert state() == (env1["id"], [info["apps"]["cmdb"]])


def test_stats_app_count_excludes_disabled_applications(world):
    db, svc, info = world
    env = svc.create_environment("统计口径", "背景：" + "说明。" * 10)
    _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"], info["apps"]["fw"]], "统计Token")
    assert svc.environment_stats(env["id"])["app_count"] == 2
    session = db.get_session()
    session.query(Application).filter_by(id=info["apps"]["fw"]).update({Application.enabled: False})
    session.commit()
    session.close()
    assert svc.environment_stats(env["id"])["app_count"] == 1


def test_rc3_environment_table_backfills_uid_version_index_and_recovers(tmp_path):
    """P2：rc.3 存量环境表回填 uid/version + 唯一索引；模拟中断后重启可继续补齐"""
    import sqlite3

    db_path = tmp_path / "rc3.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, password_hash TEXT, is_admin BOOLEAN,
                            created_at DATETIME, updated_at DATETIME);
        CREATE TABLE tokens (id INTEGER PRIMARY KEY, token TEXT, name TEXT, user_id INTEGER, enabled BOOLEAN,
                             created_at DATETIME, last_used DATETIME, environment_id INTEGER);
        CREATE TABLE applications (id INTEGER PRIMARY KEY, name TEXT, category TEXT, display_name TEXT,
                                   description TEXT, ai_notes TEXT, template JSON, enabled BOOLEAN,
                                   created_at DATETIME, updated_at DATETIME);
        CREATE TABLE environments (id INTEGER PRIMARY KEY, name TEXT, prompt TEXT, enabled BOOLEAN,
                                   created_at DATETIME, updated_at DATETIME);
        INSERT INTO users (id, username, password_hash, is_admin) VALUES (1, 'admin', 'x', 1);
        INSERT INTO applications (id, name, category, display_name, enabled) VALUES (1, 'usg', 'Firewall', '防火墙', 1);
        INSERT INTO environments (id, name, prompt, enabled) VALUES (1, '老环境A', '背景A', 1);
        INSERT INTO environments (id, name, prompt, enabled) VALUES (2, '老环境B', '背景B', 1);
        INSERT INTO tokens (id, token, name, user_id, enabled, environment_id) VALUES (1, 'tok-legacy', '旧Token', 1, 1, 1);
        """
    )
    conn.commit()
    conn.close()

    db = DatabaseManager(f"sqlite:///{db_path}")
    session = db.get_session()
    envs = session.query(Environment).order_by(Environment.id).all()
    assert len(envs) == 2 and all(e.uid and len(e.uid) >= 16 for e in envs)
    assert len({e.uid for e in envs}) == 2
    assert all(e.version == 1 for e in envs)
    app_row = session.query(Application).filter_by(id=1).first()
    assert app_row.uid and len(app_row.uid) >= 16
    token = session.get(Token, 1)
    assert token.uid and len(token.uid) >= 16 and token.environment_id == 1
    before = [e.uid for e in envs], app_row.uid, token.uid
    session.close()
    db.engine.dispose()

    def check_index(conn, table):
        name = f"ix_{table}_uid"
        indexes = {r[1]: r for r in conn.execute(f"PRAGMA index_list({table})")}
        assert indexes[name][2] == 1 and indexes[name][4] == 0
        assert [r[2] for r in conn.execute(f"PRAGMA index_info({name})")] == ["uid"]

    conn = sqlite3.connect(db_path)
    for table in ("environments", "applications", "tokens"):
        check_index(conn, table)
        conn.execute(f"DROP INDEX ix_{table}_uid")
    conn.commit()
    conn.close()

    # 三张表都已补列、回填，单独缺少唯一索引。重启补齐且不能重置 UID。
    db2 = DatabaseManager(f"sqlite:///{db_path}")
    with db2.get_session() as session:
        envs = session.query(Environment).order_by(Environment.id).all()
        assert ([e.uid for e in envs], session.get(Application, 1).uid, session.get(Token, 1).uid) == before
    conn = sqlite3.connect(db_path)
    for table in ("environments", "applications", "tokens"):
        check_index(conn, table)
    conn.close()
    db2.engine.dispose()
