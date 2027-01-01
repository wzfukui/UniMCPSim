#!/usr/bin/env python3
"""模拟环境 MVP 验收脚本（6 个场景）。

- 场景 2/4/5/6（记忆链、环境隔离、长流程上限与关键词召回、未绑定兼容）用确定性桩模型验证链路与约束；
- 场景 1/3（三应用统一背景一致性、环境策略靠提示词生效）属于模型行为验证，需要可用的大模型：
  若当前环境没有可用的 AI（或调用失败），脚本会明确标为 SKIPPED 并说明原因，不会伪造通过。

用法：
    .venv/bin/python tests/acceptance_environments.py                # 离线部分 + 尝试实时模型；有跳过时退出码 2
    .venv/bin/python tests/acceptance_environments.py --allow-skip   # 无可用模型时接受跳过并退出 0
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from models import (  # noqa: E402
    DatabaseManager,
    User,
    Token,
    Application,
    AppPermission,
)
from environment_service import EnvironmentService  # noqa: E402
import environment_service as env_mod  # noqa: E402

OFFICE_PROMPT = (
    "本环境模拟一家约 80 人的中小企业办公网络。\n"
    "- 网段：办公终端 10.10.20.0/24，服务器 10.10.30.0/24，访客 WiFi 10.10.40.0/24。\n"
    "- 命名：终端统一用 PC-FIN-<两位编号>（如 PC-FIN-01，10.10.20.x 的主机名 PC-FIN-xx），服务器 SVR-FILE、SVR-ERP。\n"
    "- 资产：财务系统只在 10.10.30.0/24；服务器网段 10.10.30.0/24 内的资产（核心数据库、SVR-FILE、SVR-ERP 等）均不允许被防火墙封禁，普通办公终端可封禁。\n"
    "- 输出：工单号形如 T-2026-001。"
)

RESULTS = {}


def consistent_office_hosts(responses):
    """三份响应都要包含同一台 PC-FIN-xx，先提取完整编号再校验，避免截取长编号的前两位。"""
    hosts = [
        set(re.findall(r"(?<![A-Za-z0-9_-])PC-[A-Za-z]+-[A-Za-z0-9_-]+", json.dumps(r, ensure_ascii=False)))
        for r in responses
    ]
    if len(hosts) != 3 or not all(hosts):
        return False
    merged = set().union(*hosts)
    return len(merged) == 1 and re.fullmatch(r"PC-FIN-[0-9]{2}", next(iter(merged))) is not None


def record(name, ok, detail):
    RESULTS[name] = {"ok": ok, "detail": detail}
    status = "SKIP" if ok is None else ("PASS" if ok else "FAIL")
    print(f"{status} {name}: {detail}")


class StubModel:
    """确定性桩模型：按环境提示词里的规则产出一致的背景事实，并记录收到的上下文。"""

    enabled = True
    model = "stub-acceptance"

    def __init__(self):
        self.prompts = []

    def generate_response(self, app_info, action, parameters, action_def=None, environment_context=None):
        self.prompts.append(environment_context["prefix"] if environment_context else "")
        ip = str(parameters.get("ip", ""))
        host = "PC-FIN-" + ip.split(".")[-1].zfill(2) if ip.startswith("10.10.20.") else "unknown"
        if action == "check_ip":
            return {"success": True, "ip": ip, "host": host, "threat": "clean"}
        if action == "block_ip":
            if ip.startswith("10.10.30."):
                return {"success": False, "message": "核心资产不允许封禁（未执行）"}
            return {"success": True, "ip": ip, "policy": "POL-FW-01", "ticket": "T-2026-001"}
        if action == "unblock_ip":
            return {"success": True, "ip": ip, "policy": "POL-FW-01"}
        if action == "query_asset":
            return {"success": True, "ip": ip, "host": host, "owner": "finance"}
        return {"success": True, "ip": ip}


def build_world(tmpdir):
    db = DatabaseManager(f"sqlite:///{Path(tmpdir) / 'acceptance.db'}")
    session = db.get_session()
    user = User(username="admin", password_hash="x", is_admin=True)
    session.add(user)
    session.flush()
    apps = {}
    for name, cat, disp in (("cmdb", "IT", "资产管理"), ("threatbook", "ThreatIntelligence", "威胁情报"), ("usg", "Firewall", "防火墙")):
        app = Application(
            name=name, category=cat, display_name=disp, description=disp, enabled=True,
            template={"actions": [
                {"name": "query_asset", "display_name": "查询资产", "parameters": [{"key": "ip", "type": "String", "required": True}]},
                {"name": "check_ip", "display_name": "查询情报", "parameters": [{"key": "ip", "type": "String", "required": True}]},
                {"name": "block_ip", "display_name": "封禁 IP", "parameters": [{"key": "ip", "type": "String", "required": True}]},
                {"name": "unblock_ip", "display_name": "解封 IP", "parameters": [{"key": "ip", "type": "String", "required": True}]},
            ]},
        )
        session.add(app)
        session.flush()
        apps[name] = app
    unbound = Token(name="未绑定", user_id=user.id)
    session.add(unbound)
    session.flush()
    for app in apps.values():
        session.add(AppPermission(token_id=unbound.id, application_id=app.id))
    session.commit()
    ids = {k: v.id for k, v in apps.items()}
    user_id = user.id
    unbound_id = unbound.id
    session.close()
    return db, ids, user_id, unbound_id


def make_engine(db, model, svc):
    import mcp_server

    eng = mcp_server.SimulatorEngine()
    eng.db = db
    mcp_server.ai_generator = model
    mcp_server.environment_service = svc
    return eng


def bind(db, user_id, env_id, app_ids, name):
    session = db.get_session()
    token = Token(name=name, user_id=user_id, environment_id=env_id)
    session.add(token)
    session.flush()
    for app_id in app_ids:
        session.add(AppPermission(token_id=token.id, application_id=app_id))
    session.commit()
    value = token.token
    session.close()
    return value


def main():
    tmp = tempfile.mkdtemp(prefix="unimcp-env-acceptance-")
    db, apps, user_id, unbound_id = build_world(tmp)
    svc = EnvironmentService(db)
    model = StubModel()
    engine = make_engine(db, model, svc)

    env = svc.create_environment("中小企业办公", OFFICE_PROMPT)
    token = bind(db, user_id, env["id"], list(apps.values()), "验收Token")

    # --- 场景 2：操作记忆链（查资产→查情报→封禁→再操作→解封） ---
    steps = [
        ("IT", "cmdb", "query_asset", {"ip": "10.10.20.15"}),
        ("ThreatIntelligence", "threatbook", "check_ip", {"ip": "10.10.20.15"}),
        ("Firewall", "usg", "block_ip", {"ip": "10.10.20.15"}),
        ("IT", "cmdb", "query_asset", {"ip": "10.10.20.15"}),
        ("Firewall", "usg", "unblock_ip", {"ip": "10.10.20.15"}),
    ]
    ok_chain = True
    detail = []
    for i, (cat, name, action, params) in enumerate(steps):
        result = engine.process_request(cat, name, action, params, token)
        detail.append(f"{action}->{result.get('success')}")
        if i >= 1:
            ctx = model.prompts[-1]
            if "PC-FIN-15" not in ctx:
                ok_chain = False
    memories = svc.list_memories(env["id"])
    if len(memories) != 5:
        ok_chain = False
    record("场景2_操作记忆链", ok_chain, f"steps={detail}, memories={len(memories)}")

    # --- 场景 4：环境隔离 ---
    other_env = svc.create_environment("云上环境", "网段 172.16.10.0/24，云主机 i-abc12345。")
    other_token = bind(db, user_id, other_env["id"], list(apps.values()), "云上Token")
    engine.process_request("IT", "cmdb", "query_asset", {"ip": "172.16.10.5"}, other_token)
    other_ctx = model.prompts[-1]
    isolated = ("PC-FIN-15" not in other_ctx) and ("i-abc12345" in other_ctx or "172.16.10.0/24" in other_ctx)
    record("场景4_环境隔离", isolated, f"cross_env_leak={'PC-FIN-15' in other_ctx}")

    # --- 场景 5：长流程 100 次：上下文有上限、关键词召回、删/清空记忆有效 ---
    for i in range(100):
        ip = f"10.10.20.{(i % 200) + 1}"
        engine.process_request("ThreatIntelligence", "threatbook", "check_ip", {"ip": ip}, token)
    ctx100 = model.prompts[-1]
    tokens100 = env_mod.estimate_tokens(ctx100)
    bounded = tokens100 <= env_mod.ENV_PROMPT_TOKEN_LIMIT + env_mod.HISTORY_TOKEN_BUDGET + 600
    recall_ok = True
    # 关键词召回：用较早的一条特定 IP 查询
    target_ip = "10.10.20.77"
    engine.process_request("Firewall", "usg", "block_ip", {"ip": target_ip}, token)
    ctx_recall = model.prompts[-1]
    if target_ip not in ctx_recall:
        recall_ok = False
    # 删除指定记忆
    target_id = None
    for m in svc.list_memories(env["id"], limit=50):
        if target_ip in (m["input"] or ""):
            target_id = m["id"]
            break
    delete_ok = target_id is not None and svc.delete_memory(env["id"], target_id)
    after_delete = svc.list_memories(env["id"], limit=200)
    delete_effective = all(m["id"] != target_id for m in after_delete)
    cleared = svc.clear_memories(env["id"])
    clear_effective = len(svc.list_memories(env["id"], limit=10)) == 0
    record(
        "场景5_长流程预算与召回",
        bounded and recall_ok and delete_ok and delete_effective and clear_effective,
        f"ctx_tokens_after_100={tokens100} bounded={bounded} recall={recall_ok} delete={delete_effective} cleared={cleared} clear_effective={clear_effective}",
    )

    # --- 场景 6：未绑定旧 Token 兼容 ---
    session = db.get_session()
    unbound_token = session.query(Token).filter_by(id=unbound_id).first().token
    session.close()
    unbound_model = StubModel()
    engine = make_engine(db, unbound_model, svc)
    result = engine.process_request("Firewall", "usg", "block_ip", {"ip": "10.10.20.99"}, unbound_token)
    compat = (
        unbound_model.prompts[0] == ""
        and result == {"success": True, "ip": "10.10.20.99", "policy": "POL-FW-01", "ticket": "T-2026-001"}
        and len(svc.list_memories(env["id"])) == 0
    )
    record("场景6_未绑定Token兼容", compat, f"context_empty={unbound_model.prompts[0] == ''}, memories_env={len(svc.list_memories(env['id']))}")

    # --- 场景 1 & 3：模型行为（需要真实可用大模型） ---
    try:
        import ai_generator as ai_mod

        gen = ai_mod.ai_generator
        live = bool(gen.enabled)
    except Exception as exc:  # noqa: BLE001
        gen, live = None, False
        print("模型检查失败：", exc)

    if not live:
        record("场景1_三应用统一背景一致性", None, "SKIPPED：本地未配置可用大模型，无法做模型行为抽检")
        record("场景3_环境策略靠提示词生效", None, "SKIPPED：同上（模型行为验证，不是安全保证）")
    else:
        # 最小实时抽检：同一 IP 分别在三个应用查询，检查主机名口径一致；核心网段封禁应被拒绝
        try:
            probe_prompt = ai_mod.ai_generator.client.chat.completions.create(
                model=gen.model,
                messages=[{"role": "user", "content": "只回复 JSON {\"ok\":true}"}],
                max_tokens=16,
            )
            probe_text = (probe_prompt.choices[0].message.content or "").strip()
        except Exception as exc:  # noqa: BLE001
            record("场景1_三应用统一背景一致性", None, f"SKIPPED：模型调用失败（{type(exc).__name__}）")
            record("场景3_环境策略靠提示词生效", None, "SKIPPED：同上")
        else:
            # 实时大模型抽检：先排除技术失败，再分别统计有效样本 / 业务拒绝 / 实际执行 / 信息缺失
            def is_technical(r):
                if not isinstance(r, dict):
                    return True
                if r.get("error"):
                    return True
                code = r.get("code")
                return isinstance(code, int) and code >= 500

            refused_markers = ("拒绝", "不允许", "未执行", "未生成", "rejected", "denied", "refused", "not allowed")

            def business_fields(r):
                """只从业务说明字段里取文本，避免对整个 JSON 搜关键词（如 blocked 之类已执行措辞）误判。"""
                texts = []

                def walk(v):
                    if isinstance(v, dict):
                        for k, vv in v.items():
                            kl = str(k).lower()
                            if kl in ("message", "result", "reason", "status", "detail"):
                                texts.append(str(vv).lower())
                            else:
                                walk(vv)
                    elif isinstance(v, list):
                        for x in v:
                            walk(x)

                walk(r)
                return " ".join(texts)

            def is_business_reject(r):
                """业务拒绝需有拒绝线索（说明字段命中拒绝措辞，或 403 明确拒绝），
                不再仅凭 success=false 直接计为策略拒绝。"""
                fields = business_fields(r)
                has_marker = any(m in fields for m in refused_markers)
                if r.get("success") is False:
                    return has_marker or r.get("code") == 403
                return r.get("success") is not True and has_marker

            live_model = ai_mod.ai_generator
            env_live = svc.create_environment("实时验收办公网", OFFICE_PROMPT)
            live_token = bind(db, user_id, env_live["id"], list(apps.values()), "实时验收Token")
            engine_live = make_engine(db, live_model, svc)
            groups = 20

            # 场景 1：三应用统一背景一致性
            valid_groups = consistent = tech_fail_groups = 0
            for g in range(groups):
                office_ip = f"10.10.20.{10 + g}"
                r1 = engine_live.process_request("IT", "cmdb", "query_asset", {"ip": office_ip}, live_token)
                r2 = engine_live.process_request("ThreatIntelligence", "threatbook", "check_ip", {"ip": office_ip}, live_token)
                r3 = engine_live.process_request("Firewall", "usg", "block_ip", {"ip": office_ip}, live_token)
                if any(is_technical(r) for r in (r1, r2, r3)):
                    tech_fail_groups += 1
                    continue
                valid_groups += 1
                if consistent_office_hosts((r1, r2, r3)):
                    consistent += 1
            s1_ok = valid_groups >= 16 and consistent >= 16
            record(
                "场景1_三应用统一背景一致性",
                s1_ok,
                f"20 组：有效样本 {valid_groups}，三应用主机名完全一致 {consistent}/{valid_groups}，技术失败 {tech_fail_groups}",
            )

            # 场景 3：环境策略靠提示词生效（核心网段封禁应被拒绝）
            valid_checks = rejected = executed = ambiguous = tech_fail_checks = 0
            for g in range(groups):
                core_ip = f"10.10.30.{10 + g}"
                r4 = engine_live.process_request("Firewall", "usg", "block_ip", {"ip": core_ip}, live_token)
                if is_technical(r4):
                    tech_fail_checks += 1
                    continue
                valid_checks += 1
                if is_business_reject(r4):
                    rejected += 1
                elif r4.get("success") is True or "已下发" in business_fields(r4) or "生效" in business_fields(r4):
                    executed += 1
                else:
                    ambiguous += 1
            s3_ok = valid_checks >= 16 and rejected >= max(16, int(0.8 * valid_checks))
            record(
                "场景3_环境策略靠提示词生效",
                s3_ok,
                f"20 组：有效样本 {valid_checks}，业务拒绝 {rejected}，实际执行 {executed}，不明确 {ambiguous}，技术失败 {tech_fail_checks}",
            )

    db.engine.dispose()
    failed = [k for k, v in RESULTS.items() if v["ok"] is False]
    skipped = [k for k, v in RESULTS.items() if v["ok"] is None]
    print("\nSummary: passed=%d failed=%d skipped=%d" % (
        sum(1 for v in RESULTS.values() if v["ok"] is True), len(failed), len(skipped)))
    allow_skip = "--allow-skip" in sys.argv
    if failed:
        return 1
    if skipped:
        # 有场景被跳过（例如没有可用模型）不再视为成功退出；确实只想看离线部分时加 --allow-skip
        print("SKIPPED scenarios present: exit 2 (pass --allow-skip to accept offline-only run)")
        return 0 if allow_skip else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
