# UniMCPSim 双时代 SDK 验证

阶段版本口径为 **v2.13.0-rc.1**，仅在此记录。此目录独立运行，不导入生产模块，不读取生产配置、数据库或密钥文件，也不发起模型请求。

## 结论与证据边界

**目标版本验收未通过，建议保留官方低层 Server 路线，先在锁定环境复验再启动迁移。** 2026-12-28 本机使用 Python 3.11.15，安装锁定依赖时终端无法解析 `pypi.org`。离线缓存中的官方 `mcp` 与 `mcp-types` 均为 2.3.0。用这两个包做预检，34 个协议用例连续三次通过。完整套件为 **34 通过、1 失败**，失败项 `test_sdk_lock` 期望两者均为 2.4.1，实测均为 2.3.0。没有跳过或放宽版本检查。该结果无法证明目标版本存在协议缺陷，也不足以批准上线。

已对照 [官方 2.4.1 发布包](https://pypi.org/project/mcp/2.4.1/)、[版本对应的低层 Server](https://github.com/modelcontextprotocol/python-sdk/blob/v2.4.1/src/mcp/server/lowlevel/server.py)、[HTTP 分派与会话管理](https://github.com/modelcontextprotocol/python-sdk/blob/v2.4.1/src/mcp/server/streamable_http_manager.py) 和 [Modern 传输实现](https://github.com/modelcontextprotocol/python-sdk/blob/v2.4.1/src/mcp/server/_streamable_http_modern.py)。源码核对只用于设计适配，以下运行结果全部来自 2.3.0。真实 legacy_client、真实代理链和真实 LLM 均未联调。

## 复验

从仓库根目录进入独立虚拟环境，使用 Python 3.11 或 3.12。正式验收要求最后一条命令全绿，含版本检查。

```bash
cd poc/dual-era-sdk
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
```

离线时可在相同平台的联网环境执行 `python -m pip download -r requirements.txt -d wheelhouse`，将目录带回后执行 `python -m pip install --no-index --find-links wheelhouse -r requirements.txt`。单独复现协议预检用 `python -m pytest -q test_protocol.py`。要重现本次旧环境，可在另一空虚拟环境中运行以下命令，保留仓库锁定不变。

```bash
sed 's/^mcp==2.4.1$/mcp==2.3.0/' requirements.txt | python -m pip install -r -
python -m pytest -q test_protocol.py
python -m pytest -q test_sdk_lock.py  # 预期失败，证明版本门槛有效
```

测试通过 HTTPX ASGITransport 直接进入 SDK 的 Starlette 应用，并显式开启应用 lifespan。无须监听端口。若需本地交互测试，可在独立终端运行以下命令。两个临时凭据只在当前环境中使用，请勿开启 shell 调试输出。

```bash
export POC_TOKEN_A="$(python -c 'import secrets; print(secrets.token_urlsafe())')"
export POC_TOKEN_B="$(python -c 'import secrets; print(secrets.token_urlsafe())')"
python gateway.py
```

仅监听 `127.0.0.1:9190`，默认 JSON。测试会另建允许 SSE 的实例。客户端须声明 `Accept: application/json, text/event-stream`。A 可访问 `/Security/VirusTotal`，B 可访问 `/Ticketing/Jira`。优先使用 Bearer，兼容单个 query 参数 `token`。重复凭据或两种来源同时出现均拒绝。命令行入口关闭 Uvicorn 默认访问日志，仅记录 HTTP 方法与白名单路径。代理和其他客户端的日志需单独屏蔽查询串和认证头。

## 请求如何执行

1. `gateway.py` 创建单个 SDK Streamable HTTP 应用，路由为 `/{category}/{product}`，关闭斜杠重定向。SDK 的请求体中间件把输入限制在 1 MiB 内。外层逐请求核对应用状态和授权，保存当次工具定义快照。后台用内存 `Store` 模拟，Flask 及原 MCP 入口保持原样。
2. Legacy 由 SDK 管理初始化、会话、通知与 DELETE。通过 `scope["user"]` 把应用路径和凭据摘要分别映射到 SDK 的 client_id 和 subject，防止同一用户跨应用复用会话，也能区分同一应用的不同凭据。摘要仅用于内存绑定。迁移后可改用数据库中不可复用的凭据 ID 和应用 ID。默认空闲超时 300 秒。
3. [SDK 按版本头分派](https://py.sdk.modelcontextprotocol.io/run/legacy-clients/)。版本头缺失或为握手版本时，网关检查是否存在 Modern 专属元数据、方法头、名称头或 `server/discover`。若有，调用 [SDK 分类器](https://github.com/modelcontextprotocol/python-sdk/blob/v2.4.1/src/mcp/shared/inbound.py) 生成拒绝原因。合法 Legacy 请求原样回放，继续传递断连事件。若所有 Modern 标志和元数据都缺失，普通 list/call 无法与 Legacy 区分，按 Legacy 校验会话。缺会话返回 400。
4. Modern 请求使用 `MCP-Protocol-Version: 2026-07-28`、`Mcp-Method`，具名调用另带 `Mcp-Name`。每次都在 `params._meta` 写入 `io.modelcontextprotocol/protocolVersion` 和 `io.modelcontextprotocol/clientCapabilities`，允许直接 list/call。SDK 生成 `resultType`，发现和列表明确设为 `ttlMs=0`、`cacheScope=private`。工具执行结果不加缓存提示。
5. `simulator.py` 的 `on_list_tools` 和 `on_call_tool` 从 `ctx.request.state` 读取同一请求的工具集。调用前用 JSON Schema 2020-12 校验，工具不存在或参数不合规返回 `-32602`。异步假生成器把入参和当前定义合成文本，超时返回 `isError=true`。测试逐字核验正常结果，避免把错误文本或空响应计作执行成功。

## 验收矩阵

在本目录执行 `python -m pytest -v test_protocol.py -k poc05`，替换末尾编号可逐项复验。下表的“通过”仅指 **2.3.0 预检**，2.4.1 全部待复验。

| 编号 | 预检结论 | 自动化证据与断言 |
|---|---|---|
| PoC-01 | 通过 | `poc01_same_url` 在 VirusTotal 同一路径完成 2025-06-18、2025-11-25 握手以及 2026-07-28 发现。三者都验证 Schema 和 `ip=192.0.2.1 → clean`。2024 用例见 12。 |
| PoC-02 | 通过 | `poc02_same_name` 同一主体并发访问两个 `lookup`，分别要求 ip、issue，Jira 返回 `issue=DEV-7 → open`，交叉传参均为 -32602。 |
| PoC-03 | 通过 | `poc03_isolation`、`poc04_change_tool_set` 验证无效凭据 401、越权发现/列表/调用 403、两种认证来源、歧义拒绝及服务端日志无凭据。 |
| PoC-04 | 通过 | `poc04_next_request`、`poc04_change_tool_set` 改必填字段、增删工具、禁用应用及撤权。已有会话和新请求均读到变化，禁用 404，撤权 403。 |
| PoC-05 | 通过 | `poc05_sessions`、`poc05_idle_expiry_and_rotation` 并发建立 8 个不同会话并逐个调用。跨主体、跨应用、未知、删除、空闲过期均 404，另测凭据轮换和其他会话存活。 |
| PoC-06 | 通过 | `poc06_no_discover` 两个主体分别直接 call 和 list，检查结果类型、列表缓存提示及无会话头。 |
| PoC-07 | 通过 | `poc07_headers`、`poc07_bad_rpc`、`poc07_no_downgrade_in_live_session` 验证缺头、重复头、头体冲突 400/-32020，头体一致但版本未知 400/-32022，缺元数据 400/-32602，未知方法 404/-32601。已有 Session 也不能使 Modern 缺头请求降级。 |
| PoC-08 | 通过 | `poc08_formats` 校验 JSON、Legacy SSE、Modern 进度事件和最终 SSE 数据。初始化完成通知为 202 且零字节。 |
| PoC-09 | 通过 | `poc09_routes` 禁止自动跟随跳转，正确路径直达，尾斜杠、额外前后缀和未知产品返回 404，无 Location。 |
| PoC-10 | 通过 | `poc10_proxy` 从 SDK 业务上下文核验 HTTPS、Host、Origin、Authorization 与三个 MCP 头。非法 Host 421、非法 Origin 403。模拟代理终止 TLS 后的 ASGI 请求，未搭建代理。 |
| PoC-11 | 通过 | `poc11_async_generator` 等待生成开始，另一客户端须在 250 ms 内完成列表且慢任务尚未结束，分别验证 350 ms 正常返回和 5 秒延迟被 350 ms 超时打断。 |
| PoC-12 | 报文模拟通过，真机待联调 | `poc12_legacy_client` 按 Selene 描述复构 2024-11-05 握手、initialized、list、call。四次请求保留带转义字符的原始 query，握手后携带 Session，无三个 Modern 头和请求元数据。JSON 和 SSE 均校验工具文本。 |

## SDK 限制和审核建议差异

- [协议的 Streamable HTTP 说明](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http) 区分旧 HTTP+SSE 和 Streamable HTTP。PoC-12 只覆盖指定客户端以旧版本号走 POST 的行为，不覆盖历史独立 SSE 端点。
- 审核示例在 `supportedVersions` 中列出三个版本。SDK 的 `_handle_discover` 仅列出 Modern 版本。保留 SDK 响应，Legacy 能力由实际握手与执行验证。
- `json_response=False` 允许 SSE。Modern 快速调用若未产生通知，SDK 仍可直接返回 JSON。测试通过 `progressToken` 和 `report_progress` 触发真实事件，客户端必须按 Content-Type 解析。
- 低层 Server 需要自行做业务参数校验。缺版本头拦截依赖 SDK 的分类器和有界请求体回放，升级应复测这两个组件。内存授权和会话仅覆盖单进程，多 worker 需要会话路由或共享策略。
- 目前没有证据表明低层 Server 无法满足需求。若锁定版本复验发现动态路由、Schema 或会话无法适配，再以同一矩阵对照 FastMCP 4.x。重点比较动态注册缓存、跨授权隔离和生命周期接入成本。本次没有引入或运行 FastMCP，也未自行实现协议栈。

## 全量迁移建议

沿用审核的 **15–24 人日总估算，含 PoC**，不含 legacy_client 自身改造。锁定包复验及客户端联调通过前，保留生产入口。

| 工作 | 人日 | 交付标准 |
|---|---:|---|
| 双时代验证 | 2–3 | 2.4.1 干净安装、版本门槛与本矩阵全部通过，保存测试记录 |
| 协议与引擎解耦 | 4–6 | 保留 Flask，接入数据库工具定义和权限，统一 Schema、错误映射与服务生命周期 |
| 安全与生成可靠性 | 4–6 | 代理和应用日志脱敏、Origin 策略、会话容量与回收、异步超时取消、限流及失败审计 |
| 客户端与回归 | 3–5 | Playground、十个预置应用、legacy_client 真机及其他 Legacy/Modern 客户端联调 |
| 交付与演示验证 | 2–4 | 校验反向代理与 SSE、镜像及离线依赖，演练回滚并补中文运维文档 |
