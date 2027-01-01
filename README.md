# UniMCPSim · 通用 MCP 模拟器

[雾帜智能 · UniMCPSim](https://github.com/flagify-com/UniMCPSim) 让开发者在接入真实产品前，先验证 MCP 客户端能否发现工具、传递参数、处理返回值和运行工作流。模拟应用按产品路径区分。管理员可以编辑动作、分配 Token 权限、配置 OpenAI 兼容模型，并在 MCP Playground 中测试。

> **v2.13.0-rc.6 模拟环境预发布版。** 默认启动和 Docker 部署仍使用 Legacy 入口，握手返回 `2025-06-18`。`2026-07-28` 仅在[独立 PoC](poc/dual-era-sdk/README.md) 中验证，尚未接入生产入口。

[快速开始](#快速开始) · [预置模拟器](#预置模拟器) · [协议兼容与迁移](#协议兼容与迁移) · [更新日志](CHANGELOG.md)

## 快速开始

### 从源码启动 Legacy 服务

建议使用 Python 3.11。以下命令从上游主仓库安装默认服务。复验双时代 PoC 时请使用包含 `poc/dual-era-sdk/` 的分支工作副本，单独安装依赖。

```bash
git clone https://github.com/flagify-com/UniMCPSim.git
cd UniMCPSim
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python start_servers.py
```

1. 在另一个终端运行 `curl -fsS http://127.0.0.1:9090/health`，确认 `status` 为 `healthy`。`version` 是项目版本，协议版本以握手结果为准。
2. 打开 `http://127.0.0.1:9091/admin/`。首次登录使用 `admin` / `admin123`，请立即修改密码并限制管理端口的访问范围。
3. 打开「Token 管理」，创建并启用一个仅授权「腾讯企业微信」的 Token。全新数据库会创建可访问全部预置应用的 Demo Token，首次初始化会在终端显示它。请妥善保管，按需禁用。
4. 按下节列出工具。启动和工具发现无需模型密钥。未启用模型时，模拟引擎使用默认响应。

### MCP 客户端配置

在「应用管理」中点击「MCP配置」，将占位符换成刚才授权的 Token。以下示例适用于使用 `baseUrl` 的 Playground 配置。外部客户端应选择支持 Legacy 握手的 Streamable HTTP 连接，并按其配置格式填写同一产品地址。

```json
{
  "mcpServers": {
    "wework": {
      "name": "腾讯企业微信模拟器",
      "type": "streamableHttp",
      "baseUrl": "http://127.0.0.1:9090/IM/WeWork?token=YOUR_TOKEN_HERE"
    }
  }
}
```

在 Playground 点击「测试连接」，应看到 `send_plain_text_message` 和 `send_markdown_message`。服务运行在其他机器或容器时，请使用客户端可达的地址。

### 用 curl 验证握手和调用

在 Bash 中执行以下命令。输入 Token 时终端不回显。初始化响应以 SSE 返回，后续请求沿用响应头里的 `mcp-session-id`。

```bash
(
  set -eu
  read -rsp '请输入已授权的 Token ' TOKEN
  echo
  url="http://127.0.0.1:9090/IM/WeWork?token=$TOKEN"
  headers=$(mktemp)
  trap 'rm -f "$headers"' EXIT
  post_mcp() {
    curl -fsS "$url" -H 'Content-Type: application/json' \
      -H 'Accept: application/json, text/event-stream' "$@"
  }
  post_mcp -D "$headers" -d '{
    "jsonrpc":"2.0","id":1,"method":"initialize",
    "params":{"protocolVersion":"2025-06-18","capabilities":{},
              "clientInfo":{"name":"curl-demo","version":"1.0"}}
  }'
  sid=$(awk 'tolower($1)=="mcp-session-id:" {print $2}' "$headers" | tr -d '\r')
  test -n "$sid" || { echo "未收到会话 ID" >&2; exit 1; }
  post_mcp -H "mcp-session-id: $sid" -d '{"jsonrpc":"2.0","method":"notifications/initialized"}'
  post_mcp -H "mcp-session-id: $sid" -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
  post_mcp -H "mcp-session-id: $sid" -d '{
    "jsonrpc":"2.0","id":3,"method":"tools/call",
    "params":{"name":"send_plain_text_message","arguments":{"message_content":"联调测试"}}
  }'
)
```

`tools/call` 直接使用列表里的动作名和参数。示例只模拟发送消息，返回值不能证明真实群聊已收到消息。若启用模型，调用可能向配置的模型服务发送参数并产生费用。

| 现象 | 先检查 |
| --- | --- |
| HTTP 401 / 403 | URL 是否带 `token`，Token 是否启用并授权当前应用 |
| HTTP 404 | 产品路径的大小写及应用启用状态 |
| HTTP 400 或 JSON-RPC 错误 | `Content-Type`、JSON 格式、方法名及 `tools/list` 返回的参数定义 |
| 工具可见但生成失败 | 在「大模型配置」测试连接，核对活跃配置、流式选项和审计日志 |

## 系统架构

![左侧为默认的 Flask 双服务，右侧为独立 SDK PoC 在同一产品地址上的 Legacy 和 Modern 分流](docs/images/diagrams/technical-architecture.svg)

[查看 PNG](docs/images/diagrams/technical-architecture.png) · [架构说明](docs/architecture.md)

- **MCP 服务**由 [mcp_server.py](mcp_server.py) 的 Flask 路由处理产品请求，手写 JSON-RPC 分派。`tools/list` 将当前应用的动作转换成工具和输入 Schema。`tools/call` 校验权限及必填参数，再由 [模拟响应生成器](ai_generator.py) 生成结果并记录审计信息。
- **管理后台**由 [admin_server.py](admin_server.py) 提供，使用 Flask 登录会话。两个服务通过 SQLAlchemy 共享 `data/unimcp.db` 中的应用、权限、提示词、模型配置和日志。MCP 会话保存在服务进程内。
- **双时代 PoC** 使用官方 Python MCP SDK 2.x 低层 `Server`、内存应用和异步模拟生成器。默认启动脚本不会启动它。PoC 测试不访问生产数据库、模型或密钥。

## 配置

### Web 管理界面

在「应用管理」填写分类、英文名和显示名称，手工编写动作或使用 AI 生成。保存后点应用名检查参数，再到「Token 管理」手动绑定权限。导入 JSON 前先导出备份，确认预览中的覆盖项。新应用需要单独授权。

「提示词管理」可调整动作生成和响应模拟模板。「MCP Playground」可测试连接、列出工具，并在配置模型后通过对话调试调用。

### 环境变量配置

在「大模型配置」中填写兼容 OpenAI API 的服务地址、模型和密钥，测试连接后保存并激活。可保存多组配置，切换后无需重启。**数据库中的有效模型配置优先**，缺少配置时使用环境变量或项目根目录的 `.env`。

![模型配置操作示意](docs/images/screenshots/multi-llm-settings.svg)

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `MCP_SERVER_PORT` / `ADMIN_SERVER_PORT` | `9090` / `9091` | 源码启动的服务端口。Compose 在文件中指定容器端口和映射 |
| `OPENAI_API_BASE_URL` | `https://api.openai.com/v1` | OpenAI 兼容接口地址 |
| `OPENAI_API_KEY` | 未设置 | 仅在本地或后台设置，勿提交 |
| `OPENAI_MODEL` | `gpt-4o-mini` | 替换为服务支持的模型名 |
| `OPENAI_ENABLE_THINKING` / `OPENAI_STREAM` | 均为 `false` | 默认关闭思考输出，模型要求流式调用时启用 Stream |
| `DEBUG` / `LOG_DIR` | `false` / `logs` | 调试日志可能包含请求、凭据和提示词 |

Legacy 产品地址为 `/<Category>/<Product>?token=<token>`。跨主机使用 HTTPS，避免在代理日志、截图和问题报告中保留查询串、会话头或模型密钥。模拟数据仅供测试。

## 预置模拟器

[初始化脚本](init_simulators.py) 在应用表为空时导入 **10 个应用、38 个动作**。已有应用时跳过导入。下表按源码顺序列出，每行选一个可在 `tools/list` 中核对的动作。

| 应用 | 产品路径 | 动作数 | 示例动作 |
| --- | --- | ---: | --- |
| 青藤云 HIDS | `/HIDS/QingTengYun-HIDS` | 5 | `get_host_id_from_ip` |
| 腾讯会议 | `/Meeting/TencentMeeting` | 2 | `create_instant_meeting` |
| Jira 工单系统 | `/Ticket/Jira` | 5 | `create_issue` |
| 华为交换机 | `/Network/HuaweiSwitch` | 10 | `display_interface_brief` |
| Cisco 3750 交换机 | `/Network/Cisco3750` | 4 | `show_version` |
| Windows LDAP Client | `/IT/LDAP` | 3 | `query_ad_user_info` |
| CMDB 资产管理系统 | `/IT/cmdb` | 2 | `query_ip_environment_info` |
| 华为 USG 防火墙 | `/Firewall/USGFirewall` | 2 | `block_ip_address` |
| 微步在线威胁情报 | `/ThreatIntelligence/Threatbook` | 3 | `query_ip_threat_intel` |
| 腾讯企业微信 | `/IM/WeWork` | 2 | `send_plain_text_message` |

## 模拟环境（Environment）

一个「模拟环境」= 名称 + 环境提示词（自然语言写下网段、命名、行为与输出要求）+ 自动维护的共享记忆，用来让同一个 MCP 群体（多个应用）在统一背景下工作。

- **绑定可选，不影响现有用法。** Token 不绑定环境时行为与之前完全一致；在 Token 管理页可选绑定一个环境，绑定后该 Token 调用的所有应用都会带上同一份环境提示词与共享记忆（客户端零改造；当前只在默认 Legacy 服务路径实现，独立双时代 PoC 仍用自己的生成器，尚未接入环境能力）。
- **管理入口：** 后台导航「模拟环境」页创建（附中小企业办公 / 大型集团多区域 / 制造业 / 云上 / 空白示例），列表显示调用数（记忆条数）、覆盖应用数、最近记忆条数、上下文 Token 量估算；记忆管理第一版只有编辑提示词、删除指定记忆、清空记忆。
- **记忆怎么来：** 每次调用直接把压缩后的输入/输出写入环境记忆（不做额外 AI 提取，仍是一次 AI 请求）。技术性失败不写入，业务拒绝写入并标记「未执行」。
- **上下文预算（阶段一）：** 最近 10 条 + 最多 5 条关键词相关（地址/主机名/域名/用户名/工单号/策略号字符串匹配），单条约 500 Token，历史约 4000 上限，环境提示词建议 ≤ 2000；阶段二滚动摘要、阶段三分层记忆见 [docs/environments.md](docs/environments.md)，本次未实现。
- **未启用 AI 时**返回通用默认结果并附带 `environment_note` 说明边界。

**从旧版升级**请先停写并备份数据库。启动迁移会补齐 Token、环境与应用的 UID，清理失去关联对象的授权。管理页会自动提交对象身份，直接调用管理 API 的脚本须按[Token 管理接口](docs/api.md#3-token-管理)更新。旧权限表单遇到对象重建时需要刷新，MCP 客户端地址和鉴权方式不变。

生成前会在一个 SQLite 快照内核对权限、读取环境背景和记忆。模型调用期间不持有数据库事务。详见[环境隔离与测试记录](docs/environments.md)。

## 协议兼容与迁移

### 如何选择入口

| 入口 | 客户端开场 | 已验证范围 |
| --- | --- | --- |
| 默认服务 `9090` | `initialize`，收到 `mcp-session-id` 后继续调用 | Legacy 握手固定返回 `2025-06-18` |
| 独立 PoC 的 Legacy 路径 | 同一产品 URL 上以 `initialize` 开场，由 SDK 管理会话 | `2024-11-05`、`2025-06-18`、`2025-11-25` |
| 独立 PoC 的 Modern 路径 | 同一产品 URL 上声明 `2026-07-28`，可直接发现、列出或调用工具 | 无状态请求，不创建 MCP 会话 |

[官方 SDK 的兼容说明](https://py.sdk.modelcontextprotocol.io/run/legacy-clients/) 区分 Legacy、Modern 和同时服务两者的 Dual-era。PoC 以请求版本头及开场报文分流，校验头与正文的一致性。`2024-11-05` 仅覆盖以该版本号发送 HTTP POST 的客户端报文，未验证历史独立 HTTP+SSE 端点。

### 2026-07-28 有哪些变化

以下概括[官方协议变更](https://modelcontextprotocol.io/specification/2026-07-28/changelog)和 [Streamable HTTP 规范](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)。PoC 的实际覆盖范围见下节。

- **请求独立。** 取消 `initialize` 握手及协议会话。每次请求在 `params._meta` 中声明 `io.modelcontextprotocol/protocolVersion` 和 `io.modelcontextprotocol/clientCapabilities`。服务端必须实现 `server/discover`，客户端可以跳过发现直接调用。
- **HTTP 路由。** POST 请求带 `MCP-Protocol-Version` 和 `Mcp-Method`。`tools/call` 等具名操作还要带 `Mcp-Name`，与正文一致。
- **结果与缓存。** 结果用 `resultType` 区分完成和需要补充输入。发现、工具列表等可缓存结果包含 `ttlMs` 和 `cacheScope`。PoC 对发现和列表返回 `0` 和 `private`。
- **通知和多轮交互。** 通过 `subscriptions/listen` 订阅变更。Tasks 移到官方扩展。多轮往返请求（MRTR）通过 `input_required` 返回输入需求，由客户端补充输入并重试原请求。

### 复验双时代 PoC

从包含 PoC 的工作副本根目录，在独立终端执行。测试直接使用 ASGI 应用，无需启动服务。

```bash
cd poc/dual-era-sdk
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
```

锁定 `mcp==2.4.1`，同时校验 `mcp-types==2.4.1`。**35 项测试通过**，覆盖 [PoC-01 至 PoC-12 验收矩阵](poc/dual-era-sdk/README.md#验收矩阵)及版本检查。验证内容包括同名工具按应用隔离、Token 权限变更、Legacy 会话并发隔离、Modern 无状态调用、请求头与错误码、JSON/SSE 和异步超时。

PoC 中的 `/Security/VirusTotal` 和 `/Ticketing/Jira` 是内存测试数据。PoC-12 模拟客户端报文。完整订阅、Tasks、MRTR、真实代理和生产模型调用均不在这次验收结论内。

### 演示联调

此前的 Legacy 联调覆盖客户端连接、实际 `tools/call` 和工作流只读调用。rc.6 仅进行了隔离测试，未验证实际部署或实时模型。

### 路线图

1. **协议与引擎解耦**，将 SDK 入口接入数据库中的工具、权限和模拟引擎，统一参数校验与错误映射。
2. **安全与生成可靠性**，完善日志脱敏、Origin 校验、会话回收、异步取消、超时和失败审计。
3. **客户端回归**，覆盖 Playground、10 个预置应用、真实客户端及 Legacy / Modern 客户端。
4. **交付验证**，实测反向代理和 SSE，验证镜像、离线包与回滚流程。完成验收前保留现有生产入口。

## Docker 与离线交付

在当前工作副本构建时可显式传入项目版本，避免将本地预发布构建标记为上游 `latest`。

```bash
export UNIMCPSIM_VERSION="$(python3 -c 'from version import get_version; print(get_version())')"
export UNIMCPSIM_IMAGE="unimcpsim:$UNIMCPSIM_VERSION"
docker compose up -d --build
docker compose ps
docker compose logs -f unimcpsim
```

[Compose](docker-compose.yml) 挂载 `./data` 和 `./logs`，重建前请备份。上游默认镜像为 `ghcr.io/flagify-com/unimcpsim:latest`。发布工作流在推送 `main`、`v*` 标签或手动触发时运行，推送本功能分支不会发布 RC 镜像。固定提交镜像、内网构建、导出校验和导入步骤见 [Docker 部署指南](docs/docker-deployment.md)。

## 开发与反馈

- [Legacy 测试说明](tests/README.md)介绍 `python tests/run_all_tests.py` 的准备工作。请在隔离环境运行，部分用例需要运行中的服务和可用模型。
- [提示词模板](docs/prompt_template_system.md) · [版本记录](version.py) · 可在[项目主页](https://github.com/flagify-com/UniMCPSim)的 Issues 中反馈问题。
