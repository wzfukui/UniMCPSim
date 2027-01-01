"""用文件型 SQLite 的独立连接验证鉴权快照、写锁顺序与过期表单。"""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import event

from test_environments import (
    _add_app, _bind_token, _form, _request_objects, _seed_memory,
    admin_client, engine, world,
)
from models import Application, AppPermission, Environment, EnvironmentMemory, Token


@pytest.mark.parametrize("change", ["environment", "token", "application", "rebind", "revoke", "disable"])
def test_stale_request_never_reaches_model(engine, change, monkeypatch):
    eng, model, svc, db, info = engine
    env = svc.create_environment("原环境", "原背景")
    app_id = info["apps"]["fw"]
    tid = _bind_token(db, info["user_id"], env["id"], [app_id])
    identity, app = _request_objects(db, tid, "usg")
    if change == "environment":
        assert svc.delete_environment(env["id"])
        replacement = svc.create_environment("原环境", "重建后的背景")
        assert replacement["id"] == env["id"] and replacement["uid"] != env["uid"]
    elif change == "rebind":
        replacement = svc.create_environment("其他环境", "改绑后的背景")
    with db.get_session() as s:
        token = s.get(Token, tid)
        if change in ("environment", "rebind"):
            token.environment_id = replacement["id"]
        elif change == "token":
            s.delete(token)
            s.flush()
            # 即使凭据也原样恢复，重建对象的独立 UID 仍须拦住旧请求。
            token = Token(name="重建", user_id=info["user_id"], environment_id=env["id"],
                          token=identity["token"])
            s.add(token)
            s.flush()
            assert token.id == tid and token.uid != identity["uid"]
            s.add(AppPermission(token_id=tid, application_id=app_id))
        elif change == "application":
            s.delete(s.get(Application, app_id))
            s.flush()
            new = _add_app(s, app.name, app.category, app.display_name)
            assert new.id == app.id and new.uid != app.uid
            s.add(AppPermission(token_id=tid, application_id=new.id))
        elif change == "revoke":
            assert s.query(AppPermission).filter_by(token_id=tid).delete() == 1
        elif change == "disable":
            token.enabled = False
        s.add(EnvironmentMemory(environment_id=token.environment_id, application_id=app_id,
                                action="new", output="变更后的内容"))
        s.commit()
    # 路由必须传递入口的快照。若分派时重新按凭据、路径解析，将可能得到重建的对象。
    import mcp_server
    monkeypatch.setattr(mcp_server, "simulator", eng)
    monkeypatch.setattr(mcp_server, "db_manager", db)
    initial = [(identity, app, True)]
    resolve = db.resolve_request
    monkeypatch.setattr(db, "resolve_request", lambda *args: initial.pop() if initial else resolve(*args))
    response = mcp_server.app.test_client().post(
        "/Firewall/usg", query_string={"token": identity["token"]},
        json={"jsonrpc": "2.0", "method": "tools/call", "id": 1,
              "params": {"name": "block_ip", "arguments": {"ip": "192.0.2.1"}}})
    assert response.status_code == 200 and not initial
    data = json.loads(response.text.split("data: ", 1)[1])
    assert json.loads(data["result"]["content"][0]["text"]) == {"error": "Access changed", "code": 403}
    assert model.calls == []


def test_wal_reader_keeps_snapshot_across_environment_recreation(engine):
    """读者已读取授权和背景，写者在读记忆前提交同 ID 重建，结果只能来自原快照。"""
    eng, model, svc, db, info = engine
    with db.engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode=WAL").scalar() == "wal"
    env = svc.create_environment("同名", "原背景")
    aid = info["apps"]["fw"]
    tid = _bind_token(db, info["user_id"], env["id"], [aid])
    _seed_memory(db, env["id"], aid, "old", "{}", "原记忆")
    identity, app = _request_objects(db, tid, "usg")
    changed = []

    def replace_before_memory_read(conn, cursor, sql, *args):
        if changed or not sql.startswith("SELECT") or "FROM environment_memories" not in sql:
            return
        assert conn.connection.driver_connection.in_transaction
        changed.append(True)
        # 读者仍持有连接，写者必须从连接池取得另一条连接。
        assert svc.delete_environment(env["id"])
        new = svc.create_environment("同名", "替换背景")
        assert new["id"] == env["id"] and new["uid"] != env["uid"]
        with db.get_session() as writer:
            writer.get(Token, tid).environment_id = new["id"]
            writer.commit()
        _seed_memory(db, new["id"], aid, "new", "{}", "替换记忆")

    event.listen(db.engine, "before_cursor_execute", replace_before_memory_read)
    try:
        result = eng.process_request(app.category, app.name, "block_ip", {"ip": "192.0.2.1"}, identity["token"])
    finally:
        event.remove(db.engine, "before_cursor_execute", replace_before_memory_read)
    assert changed and result["success"]
    prefix = model.calls[0]["environment_context"]["prefix"]
    assert "原背景" in prefix and "原记忆" in prefix and "替换" not in prefix
    assert [m["output"] for m in svc.list_memories(env["id"])] == ["替换记忆"]


def _wait_for_writer(db, holding_session, operation):
    """让另一个线程在持锁期间尝试保存，检查第一条 SQL 和解锁后的实际结果。"""
    started = Event()
    statements = []
    owner = holding_session.connection().connection.driver_connection

    def observe(conn, cursor, sql, *args):
        if conn.connection.driver_connection is not owner:
            statements.append(sql)
            if sql == "BEGIN IMMEDIATE":
                started.set()

    event.listen(db.engine, "before_cursor_execute", observe)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(operation)
            try:
                assert started.wait(3) and not future.done()
                assert statements == ["BEGIN IMMEDIATE"]
            finally:
                holding_session.commit()
            return future.result(timeout=5)
    finally:
        event.remove(db.engine, "before_cursor_execute", observe)


@pytest.mark.parametrize("mode", ["bind", "unbind", "omit"])
@pytest.mark.parametrize("target", ["application", "token"])
def test_save_waits_for_concurrent_delete(admin_client, mode, target):
    client, svc, db, info = admin_client
    env = svc.create_environment("环境", "背景")
    aid, other = info["apps"]["fw"], info["apps"]["cmdb"]
    tid = _bind_token(db, info["user_id"], env["id"], [other])
    fields = {"bind": {"environment_id": env["id"]}, "unbind": {"environment_id": None}, "omit": {}}[mode]
    form = _form(db, tid, app_ids=[aid], **fields)
    with db.get_session() as deleting:
        if target == "application":
            deleting.delete(deleting.get(Application, aid))
        else:
            deleting.delete(deleting.get(Token, tid))
        deleting.flush()
        response = _wait_for_writer(db, deleting, lambda: client.put(f"/admin/api/tokens/{tid}/apps", json=form))
    assert response.status_code == (400 if target == "application" else 404)
    with db.get_session() as s:
        assert s.query(AppPermission).filter_by(token_id=tid, application_id=aid).count() == 0
        if target == "application":
            assert s.get(Token, tid).environment_id == env["id"]
            assert [p.application_id for p in s.get(Token, tid).app_permissions] == [other]
            assert _add_app(s, "new", "IT", "新应用").id == aid
            assert s.query(AppPermission).filter_by(application_id=aid).count() == 0
        else:
            new = Token(name="新对象", user_id=info["user_id"])
            s.add(new)
            s.flush()
            assert new.id == tid and new.app_permissions == []


@pytest.mark.parametrize("target", ["application", "token", "environment"])
def test_stale_form_rejected_after_id_reuse(admin_client, target):
    client, svc, db, info = admin_client
    original = svc.create_environment("原环境", "原背景")
    env = svc.create_environment("目标", "背景")
    aid, other = info["apps"]["fw"], info["apps"]["cmdb"]
    tid = _bind_token(db, info["user_id"], original["id"], [other])
    path = f"/admin/api/tokens/{tid}/apps"
    form = _form(db, tid, app_ids=[aid], environment_id=env["id"])
    response = client.get(path)
    assert response.headers["X-Token-Uid"] == form["token_uid"]
    assert response.get_json()[0]["uid"] == _form(db, app_ids=[other])["app_uids"][str(other)]
    if target == "application":
        assert client.delete(f"/admin/api/apps/{aid}").status_code == 200
        with db.get_session() as s:
            new = _add_app(s, "usg", "Firewall", "重建")
            assert new.id == aid and new.uid != form["app_uids"][str(aid)]
            s.commit()
    elif target == "token":
        assert client.delete(f"/admin/api/tokens/{tid}").status_code == 200
        new_id = _bind_token(db, info["user_id"], original["id"], [other])
        assert new_id == tid and _form(db, tid)["token_uid"] != form["token_uid"]
    else:
        assert svc.delete_environment(env["id"])
        new = svc.create_environment("目标", "新背景")
        assert new["id"] == env["id"] and new["uid"] != form["environment_uid"]
    assert client.put(path, json=form).status_code == 409
    if target != "token":
        assert client.post("/admin/api/tokens", json=dict(form, name="过期创建")).status_code == 409
    if target != "application":
        assert client.patch(f"/admin/api/tokens/{tid}", json=form).status_code == 409
    if target != "environment":
        del form["environment_uid"], form["environment_id"]
        assert client.put(path, json=form).status_code == 409
        assert client.put(path, json=dict(form, environment_id=None)).status_code == 409
    with db.get_session() as s:
        assert s.query(Token).filter_by(name="过期创建").count() == 0
        assert s.get(Token, tid).environment_id == original["id"]
        assert [p.application_id for p in s.get(Token, tid).app_permissions] == [other]


@pytest.mark.parametrize("change", ["clear", "revoke", "rebind"])
def test_memory_waits_for_concurrent_change(world, change):
    db, svc, info = world
    env = svc.create_environment("环境", "背景")
    aid = info["apps"]["fw"]
    tid = _bind_token(db, info["user_id"], env["id"], [aid])
    identity, app = _request_objects(db, tid, "usg")
    ctx = svc.build_environment_context(identity, app, "block_ip", {})
    with db.get_session() as writer:
        if change == "clear":
            writer.get(Environment, env["id"]).version += 1
        elif change == "revoke":
            writer.query(AppPermission).filter_by(token_id=tid).delete()
        else:
            writer.get(Token, tid).environment_id = None
        writer.flush()
        result = _wait_for_writer(db, writer, lambda: svc.record_memory(
            identity, app, "block_ip", {}, {"success": True}, env_identity=ctx, app_uid=app.uid))
        assert result is None
    assert svc.list_memories(env["id"]) == []


def test_audit_failure_and_capacity_do_not_change_model_result(engine, monkeypatch):
    eng, model, svc, db, info = engine
    env = svc.create_environment("环境", "背景")
    aid = info["apps"]["fw"]
    tid = _bind_token(db, info["user_id"], env["id"], [aid])
    identity, app = _request_objects(db, tid, "usg")
    with db.get_session() as s:
        s.add_all(EnvironmentMemory(environment_id=env["id"], application_id=aid, action=str(i))
                  for i in range(1000))
        s.commit()

    def fail(**kwargs):
        raise RuntimeError("audit unavailable")

    def generate(**kwargs):
        assert db.engine.pool.checkedout() == 0
        return {"success": True}

    monkeypatch.setattr(db, "log_action", fail)
    model.responder = generate
    assert eng.process_request(app.category, app.name, "block_ip", {"ip": "192.0.2.1"}, identity["token"]) == {"success": True}
    with db.get_session() as s:
        rows = s.query(EnvironmentMemory).order_by(EnvironmentMemory.id).all()
        assert len(rows) == 1000 and rows[0].action == "1" and rows[-1].action == "block_ip"
    assert svc.get_environment(env["id"])["updated_at"] == env["updated_at"]


def test_disabled_token_not_counted_in_coverage(world):
    db, svc, info = world
    env = svc.create_environment("环境", "背景")
    tid = _bind_token(db, info["user_id"], env["id"], [info["apps"]["fw"]])
    _bind_token(db, info["user_id"], env["id"], [info["apps"]["cmdb"]])
    with db.get_session() as s:
        s.get(Token, tid).enabled = False
        s.commit()
    stats = svc.environment_stats(env["id"])
    assert stats["token_count"] == 2 and stats["app_count"] == 1


def test_old_deselection_cannot_revoke_replacement_or_unbind_new_environment(admin_client):
    client, svc, db, info = admin_client
    aid = info["apps"]["fw"]
    env = svc.create_environment("原环境", "背景")
    tid = _bind_token(db, info["user_id"], env["id"], [aid])
    path = f"/admin/api/tokens/{tid}/apps"
    old = _form(db, tid, app_ids=[], environment_id=None, original_environment_uid=env["uid"],
                original_app_uids=_form(db, app_ids=[aid])["app_uids"])
    assert client.delete(f"/admin/api/apps/{aid}").status_code == 200
    with db.get_session() as s:
        assert _add_app(s, "usg", "Firewall", "新应用").id == aid
        s.commit()
    assert client.put(path, json=_form(db, tid, app_ids=[aid])).status_code == 200
    assert client.put(path, json=old).status_code == 409
    old["original_app_uids"] = _form(db, app_ids=[aid])["app_uids"]
    assert svc.delete_environment(env["id"])
    new = svc.create_environment("原环境", "新背景")
    assert new["id"] == env["id"] and new["uid"] != env["uid"]
    assert client.patch(f"/admin/api/tokens/{tid}", json=_form(db, tid, environment_id=new["id"])).status_code == 200
    assert client.put(path, json=old).status_code == 409
    with db.get_session() as s:
        assert s.get(Token, tid).environment_id == new["id"]
        assert [p.application_id for p in s.get(Token, tid).app_permissions] == [aid]


def test_create_token_waits_for_application_delete(admin_client):
    client, svc, db, info = admin_client
    aid = info["apps"]["fw"]
    form = _form(db, name="等待创建", app_ids=[aid])
    with db.get_session() as deleting:
        deleting.delete(deleting.get(Application, aid))
        deleting.flush()
        response = _wait_for_writer(db, deleting, lambda: client.post("/admin/api/tokens", json=form))
    assert response.status_code == 400
    with db.get_session() as s:
        assert not s.query(Token).filter_by(name="等待创建").count()
        assert not s.query(AppPermission).filter_by(application_id=aid).count()


def test_real_busy_timeout_isolates_memory_and_audit(engine, monkeypatch):
    import mcp_server
    from models import AuditLog

    eng, model, svc, db, info = engine
    env = svc.create_environment("环境", "背景")
    tid = _bind_token(db, info["user_id"], env["id"], [info["apps"]["fw"]])
    identity, app = _request_objects(db, tid, "usg")
    errors = []
    monkeypatch.setattr(mcp_server.mcp_logger, "error", errors.append)

    def short_wait(conn, *args):
        conn.execute("PRAGMA busy_timeout=20")

    with db.get_session() as holding:
        holding.connection().exec_driver_sql("BEGIN IMMEDIATE")
        event.listen(db.engine, "checkout", short_wait)
        try:
            result = eng.process_request(app.category, app.name, "block_ip", {"ip": "192.0.2.1"}, identity["token"])
        finally:
            event.remove(db.engine, "checkout", short_wait)
    assert result["success"] and len(model.calls) == 1
    assert errors == ["environment memory write failed: OperationalError", "audit write failed: OperationalError"]
    with db.get_session() as s:
        assert s.query(AuditLog).count() == s.query(EnvironmentMemory).count() == 0
