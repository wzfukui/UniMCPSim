# API 参考文档

本文介绍默认 Legacy 服务。示例中的 VirusTotal、扫描器等需自行配置。[预置清单](../README.md#预置模拟器)和[可运行示例](../README.md#用-curl-验证握手和调用)见项目主页。[双时代 PoC](../poc/dual-era-sdk/README.md) 独立运行。

## 目录

- [MCP Server API](#mcp-server-api)
- [Admin Server API](#admin-server-api)
- [认证方式](#认证方式)
- [错误处理](#错误处理)
- [示例代码](#示例代码)

---

## MCP Server API

### 基础信息

- **Base URL**: `http://localhost:9090` (默认端口，可通过环境变量配置)
- **协议**: HTTP/HTTPS
- **认证**: Token 参数 (`?token=xxx`)
- **Content-Type**: `application/json`

### 1. 健康检查

检查 MCP Server 是否正常运行。

**端点**: `GET /health`

**请求示例**:
```bash
curl http://localhost:9090/health
```

**响应**:
```json
{
  "status": "healthy",
  "service": "UniMCPSim",
  "version": "2.13.0-rc.6"
}
```

### 2. 产品专用端点

访问特定产品的 MCP 服务。

**端点**: `POST /{Category}/{Product}?token={token}`

**URL 参数**:
- `Category`: 应用分类 (如 HIDS, IM, Network)
- `Product`: 产品名称 (如 QingTengYun-HIDS, WeWork, HuaweiSwitch)
- `token`: 访问令牌 (必需)

**支持的 MCP 方法**:

#### 2.1 初始化 (initialize)

POST 成功后从 SSE 的 `data:` 行读取 JSON-RPC 响应。记录初始化响应头中的 `mcp-session-id`，在后续请求中携带。以下仅展示消息体。

**请求体**:
```json
{
  "jsonrpc": "2.0",
  "method": "initialize",
  "params": {
    "protocolVersion": "2025-06-18",
    "capabilities": {},
    "clientInfo": {
      "name": "test-client",
      "version": "1.0.0"
    }
  },
  "id": 1
}
```

**响应**:
```json
{
  "jsonrpc": "2.0",
  "result": {
    "protocolVersion": "2025-06-18",
    "capabilities": {
      "tools": {},
      "resources": {},
      "prompts": {}
    },
    "serverInfo": {
      "name": "UniMCPSim",
      "version": "2.13.0-rc.6"
    }
  },
  "id": 1
}
```

#### 2.2 列出工具 (tools/list)

**请求体**:
```json
{
  "jsonrpc": "2.0",
  "method": "tools/list",
  "id": 1
}
```

**响应**:
```json
{
  "jsonrpc": "2.0",
  "result": {
    "tools": [
      {
        "name": "scan_url",
        "description": "扫描指定URL的安全漏洞",
        "inputSchema": {
          "type": "object",
          "properties": {
            "target_url": {
              "type": "string",
              "description": "目标URL"
            },
            "scan_type": {
              "type": "string",
              "description": "扫描类型: quick/full"
            }
          },
          "required": ["target_url"]
        }
      }
    ]
  },
  "id": 1
}
```

#### 2.3 调用工具 (tools/call)

**请求体**:
```json
{
  "jsonrpc": "2.0",
  "method": "tools/call",
  "params": {
    "name": "scan_url",
    "arguments": {
      "target_url": "https://example.com",
      "scan_type": "quick"
    }
  },
  "id": 2
}
```

**响应**:
```json
{
  "jsonrpc": "2.0",
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"success\":true,\"scan_id\":\"scan_20241017_123456\",\"vulnerabilities\":{\"high\":0,\"medium\":2,\"low\":5}}"
      }
    ]
  },
  "id": 2
}
```

#### 2.4 其他方法

当前产品入口还处理 `ping` 和 `notifications/initialized`。`resources/list` 返回 `{"resources":[]}`，尚未实现 `prompts/list`。未实现的方法返回 JSON-RPC 错误 `-32601`。

### 完整请求示例

参见[企业微信握手、工具发现及调用](../README.md#用-curl-验证握手和调用)。

---

## Admin Server API

### 基础信息

- **Base URL**: `http://localhost:9091` (默认端口，可通过环境变量配置)
- **认证**: Session Cookie (登录后自动设置)
- **Content-Type**: `application/json`

### 1. 认证相关

#### 1.1 登录

**端点**: `POST /admin/login`

**请求体**:
```json
{
  "username": "admin",
  "password": "admin123"
}
```

**响应**:
```json
{
  "message": "登录成功",
  "username": "admin"
}
```

**错误响应**:
```json
{
  "error": "用户名或密码错误"
}
```

#### 1.2 登出

**端点**: `GET /admin/logout`

**响应**: 重定向到登录页面

#### 1.3 修改密码

**端点**: `POST /admin/change-password`

**请求体**:
```json
{
  "old_password": "admin123",
  "new_password": "new_password_123"
}
```

**响应**:
```json
{
  "message": "密码修改成功"
}
```

### 2. 应用管理

#### 2.1 获取应用列表

**端点**: `GET /admin/api/apps`

返回应用对象数组，包含 `id`、`uid`、`name`、`category`、`display_name`、`description`、`ai_notes`、`enabled` 和 `created_at`。编辑 Token 权限时须保存所选应用的 `uid`。

#### 2.2 创建应用

**端点**: `POST /admin/api/apps`

**请求体**:
```json
{
  "category": "Security",
  "name": "NewScanner",
  "display_name": "新扫描器",
  "description": "扫描器描述",
  "ai_notes": "特殊要求说明",
  "template": {
    "actions": [
      {
        "name": "scan",
        "display_name": "扫描",
        "description": "执行扫描",
        "parameters": [
          {
            "key": "target",
            "type": "String",
            "required": true,
            "description": "扫描目标"
          }
        ]
      }
    ]
  }
}
```

创建成功后返回 `id`、`uid` 和 `message`。新应用需手动授权。

#### 2.3 更新应用

**端点**: `PUT /admin/api/apps/{app_id}`

**请求体**: 同创建应用

**响应**:
```json
{
  "message": "应用更新成功"
}
```

#### 2.4 删除应用

**端点**: `DELETE /admin/api/apps/{app_id}`

**响应**:
```json
{
  "message": "应用删除成功"
}
```

#### 2.5 导出应用配置 (v2.8.0)

导出应用配置为JSON文件，支持导出全部应用或选择性导出指定应用。

**端点**: `GET /admin/api/apps/export`

**URL 参数**:
- `ids` (可选): 逗号分隔的应用ID列表，如 `?ids=1,2,3`。不提供则导出全部应用。

**请求示例**:
```bash
# 导出全部应用
curl -H "Cookie: session=xxx" http://localhost:9091/admin/api/apps/export

# 导出指定应用
curl -H "Cookie: session=xxx" http://localhost:9091/admin/api/apps/export?ids=1,2,3
```

**响应**:
```json
{
  "version": "1.0",
  "export_time": "2025-11-08T13:01:28.776127+00:00",
  "count": 2,
  "applications": [
    {
      "category": "Security",
      "name": "VirusTotal",
      "display_name": "VirusTotal API",
      "description": "在线病毒扫描和威胁情报平台",
      "ai_notes": "响应包含检测结果、文件哈希、扫描引擎详情",
      "template": {
        "actions": [
          {
            "name": "scan_file",
            "display_name": "扫描文件",
            "description": "提交文件进行病毒扫描",
            "parameters": [
              {
                "key": "file_url",
                "type": "String",
                "required": true,
                "description": "文件URL地址"
              }
            ]
          }
        ]
      },
      "enabled": true
    }
  ]
}
```

#### 2.6 导入应用配置 (v2.8.0)

从JSON文件导入应用配置。自动识别同名应用（按category+name匹配）并直接覆盖。

**端点**: `POST /admin/api/apps/import`

**请求体**: 导出的JSON格式配置文件

**请求示例**:
```bash
curl -X POST \
  -H "Cookie: session=xxx" \
  -H "Content-Type: application/json" \
  -d @exported-apps.json \
  http://localhost:9091/admin/api/apps/import
```

**响应**:
```json
{
  "success": true,
  "results": {
    "total": 10,
    "created": 3,
    "updated": 7,
    "failed": 0,
    "errors": []
  }
}
```

**错误响应**:
```json
{
  "success": true,
  "results": {
    "total": 5,
    "created": 2,
    "updated": 2,
    "failed": 1,
    "errors": [
      {
        "index": 3,
        "app": "Security/InvalidApp",
        "error": "名称只能包含字母、数字、下划线和连字符"
      }
    ]
  }
}
```

**注意事项**:
- 导入操作需要管理员权限
- 同名应用（category + name匹配）将被直接覆盖
- 导入成功后需要在Token管理页面手动绑定访问权限
- 支持完整的字段验证（category和name规则检查）

### 3. Token 管理

rc.6 起，管理接口用独立的 `uid` 识别对象。整数 ID 可在删除后复用。请从打开表单时取得的列表中读取 UID，保存时原样提交。UID 不能用作 MCP 访问凭据。

#### 3.1 查询

- `GET /admin/api/tokens` 返回数组。每个对象包含 `id`、`uid`、`name`、`token`、`enabled`、`created_at`、`last_used`、`app_count`、`environment_id`、`environment_uid` 和 `environment_name`。请勿记录完整响应。
- `GET /admin/api/tokens/{token_id}/apps` 返回已授权应用数组，响应头 `X-Token-Uid` 标明所属 Token，即使数组为空也可核对。
- `GET /admin/api/apps` 和 `GET /admin/api/environments` 返回的对象均有 `id` 与 `uid`。

#### 3.2 创建

`POST /admin/api/tokens` 至少提交 `{"name":"测试用"}`，成功时返回 `id`、`uid` 和 `token`。可选的应用与环境字段遵循下方规则。

#### 3.3 更新权限与绑定

`PUT /admin/api/tokens/{token_id}/apps` 要求 `token_uid` 和完整的 `app_ids`。每个选中应用的 UID 放入 `app_uids`，键为十进制 ID 字符串。空数组撤销全部授权。以下 UID 仅为示意。

```json
{
  "token_uid": "token-object-uid",
  "app_ids": [1, 2],
  "app_uids": {"1": "app-one-uid", "2": "app-two-uid"},
  "environment_id": 3,
  "environment_uid": "environment-three-uid",
  "original_app_uids": {"1": "app-one-uid"},
  "original_environment_uid": null
}
```

- 绑定时同时提交 `environment_id` 和 `environment_uid`。传 `environment_id: null` 解绑，省略该字段保留原绑定。
- 管理页还提交打开时的授权映射 `original_app_uids`，修改绑定时提交原环境 `original_environment_uid`（未绑定为 null）。脚本可提供这两项以检测并发编辑。
- 保存成功返回 `success`、`app_count` 和 `environment_id`。目标 Token 不存在返回 404，应用或环境不存在返回 400，缺少必要身份或身份冲突返回 409。遇到冲突应刷新并重新确认选择。
- `PATCH /admin/api/tokens/{token_id}` 提交 `token_uid`，可更新 `enabled` 或按上述规则修改绑定。应用授权保持不变。

#### 3.4 删除

`DELETE /admin/api/tokens/{token_id}` 成功返回 `{"success":true}`，同时删除该 Token 的授权。

### 4. 提示词模板管理

#### 4.1 获取模板列表

**端点**: `GET /admin/api/prompts`

**响应**:
```json
{
  "prompts": [
    {
      "id": 1,
      "name": "response_simulation",
      "display_name": "响应模拟提示词",
      "description": "用于模拟MCP工具调用响应",
      "template": "你是{app_display_name}系统的模拟器...",
      "variables": [...],
      "enabled": true
    }
  ]
}
```

#### 4.2 更新模板

**端点**: `PUT /admin/api/prompts/{prompt_id}`

**请求体**:
```json
{
  "template": "修改后的模板内容..."
}
```

**响应**:
```json
{
  "message": "模板更新成功"
}
```

### 5. 大模型配置 (v2.6.0+)

#### 5.1 获取配置

**端点**: `GET /admin/api/llm-config`

**响应**:
```json
{
  "api_key": "sk-xxx***xxx",
  "api_base_url": "https://api.openai.com/v1",
  "model_name": "gpt-4o-mini",
  "enable_thinking": false,
  "enable_stream": false
}
```

> 注意: API Key 会自动脱敏显示

#### 5.2 保存配置

**端点**: `POST /admin/api/llm-config`

**请求体**:
```json
{
  "api_key": "sk-xxxxxxxxxxxxxxxx",
  "api_base_url": "https://api.openai.com/v1",
  "model_name": "gpt-4o-mini",
  "enable_thinking": false,
  "enable_stream": false
}
```

**响应**:
```json
{
  "message": "配置保存成功，已重新加载配置"
}
```

#### 5.3 测试连接

**端点**: `POST /admin/api/llm-config/test`

**请求体**: 同保存配置

**响应** (成功):
```json
{
  "success": true,
  "message": "连接测试成功",
  "model": "gpt-4o-mini",
  "response": "我是一个AI助手...",
  "duration": "1.23秒"
}
```

**响应** (失败):
```json
{
  "success": false,
  "error": "API Key无效或网络连接失败"
}
```

### 6. 操作日志

#### 6.1 获取日志列表

**端点**: `GET /admin/api/logs`

**查询参数**:
- `page`: 页码 (默认1)
- `per_page`: 每页数量 (默认50)
- `action`: 过滤操作类型 (可选)

**响应**:
```json
{
  "logs": [
    {
      "id": 123,
      "user_id": 1,
      "username": "admin",
      "action": "create_app",
      "target_type": "Application",
      "target_id": 10,
      "details": {...},
      "ip_address": "127.0.0.1",
      "created_at": "2024-10-17T15:30:00Z"
    }
  ],
  "total": 500,
  "page": 1,
  "per_page": 50
}
```

---

## 认证方式

### MCP Server 认证

使用 URL 参数传递 Token：

```
http://localhost:9090/{Category}/{Product}?token={your_token}
```

Token 验证流程：
1. 从 URL 参数提取 token
2. 查询数据库验证 token 是否存在且启用
3. 检查 token 对应用的访问权限
4. 验证通过后继续处理请求

### Admin Server 认证

使用 Session Cookie：

1. 通过 `/admin/login` 登录
2. 服务器设置 Session Cookie
3. 后续请求自动携带 Cookie
4. 服务器验证 Session 有效性

---

## 错误处理

### HTTP 状态码

| 状态码 | 说明 |
|--------|------|
| 200 | 请求成功 |
| 400 | 请求参数错误 |
| 401 | 未授权 (Token无效或未登录) |
| 403 | 禁止访问 (无权限) |
| 404 | 资源不存在 |
| 406 | 不可接受 (缺少必需的Accept头) |
| 500 | 服务器内部错误 |

### 错误响应格式

```json
{
  "error": "错误描述信息",
  "code": "ERROR_CODE",
  "details": {
    "field": "具体错误字段",
    "message": "详细错误信息"
  }
}
```

### 常见错误

#### MCP Server 错误

**Token 无效**:
```json
{
  "jsonrpc": "2.0",
  "error": {
    "code": -32000,
    "message": "Invalid or missing token"
  },
  "id": 1
}
```

**应用不存在**:
```json
{
  "jsonrpc": "2.0",
  "error": {
    "code": -32001,
    "message": "Application not found: Security/InvalidApp"
  },
  "id": 1
}
```

**动作不存在**:
```json
{
  "jsonrpc": "2.0",
  "error": {
    "code": -32002,
    "message": "Action not found: invalid_action"
  },
  "id": 1
}
```

#### Admin Server 错误

**未登录**:
```json
{
  "error": "Unauthorized",
  "message": "请先登录"
}
```

**应用名称验证失败**:
```json
{
  "error": "应用名称只能包含字母、数字、下划线和连字符"
}
```

---

## 示例代码

### Python 示例

```python
import requests

# MCP Server 调用
def call_mcp_tool():
    url = "http://localhost:9090/Security/VirusTotal"
    params = {"token": "demo-token-123"}
    payload = {
        "jsonrpc": "2.0",
        "method": "tools/call",
        "params": {
            "name": "query_ip",
            "arguments": {"ip": "8.8.8.8"}
        },
        "id": 1
    }

    response = requests.post(url, params=params, json=payload)
    return response.json()

# Admin Server 调用
def create_app():
    # 先登录
    session = requests.Session()
    session.post(
        "http://localhost:9091/admin/login",
        json={"username": "admin", "password": "admin123"}
    )

    # 创建应用
    app_data = {
        "category": "Security",
        "name": "NewScanner",
        "display_name": "新扫描器",
        "description": "描述",
        "actions": [...]
    }

    response = session.post(
        "http://localhost:9091/admin/api/apps",
        json=app_data
    )
    return response.json()
```

### JavaScript 示例

```javascript
// MCP Server 调用
async function callMcpTool() {
  const url = "http://localhost:9090/Security/VirusTotal?token=demo-token-123";
  const payload = {
    jsonrpc: "2.0",
    method: "tools/call",
    params: {
      name: "query_ip",
      arguments: { ip: "8.8.8.8" }
    },
    id: 1
  };

  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });

  return await response.json();
}

// Admin Server 调用
async function createApp() {
  // 先登录
  await fetch("http://localhost:9091/admin/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      username: "admin",
      password: "admin123"
    }),
    credentials: "include" // 重要：携带Cookie
  });

  // 创建应用
  const appData = {
    category: "Security",
    name: "NewScanner",
    display_name: "新扫描器",
    description: "描述",
    actions: [...]
  };

  const response = await fetch("http://localhost:9091/admin/api/apps", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(appData),
    credentials: "include" // 重要：携带Cookie
  });

  return await response.json();
}
```

### cURL 示例

```bash
# MCP Server - 查询威胁情报
curl -X POST "http://localhost:9090/Security/VirusTotal?token=demo-token-123" \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "tools/call",
    "params": {
      "name": "query_ip",
      "arguments": {"ip": "8.8.8.8"}
    },
    "id": 1
  }'

# Admin Server - 登录
curl -X POST "http://localhost:9091/admin/login" \
  -H "Content-Type: application/json" \
  -c cookies.txt \
  -d '{"username": "admin", "password": "admin123"}'

# Admin Server - 创建应用 (使用保存的Cookie)
curl -X POST "http://localhost:9091/admin/api/apps" \
  -H "Content-Type: application/json" \
  -b cookies.txt \
  -d '{
    "category": "Security",
    "name": "NewScanner",
    "display_name": "新扫描器",
    "description": "描述",
    "actions": [...]
  }'
```

---

## 速率限制

当前版本暂未实现速率限制，后续版本将添加：

- MCP Server: 100 请求/分钟/Token
- Admin Server: 60 请求/分钟/IP

---

> **相关文档**: [架构设计](architecture.md) | [提示词模板系统](prompt_template_system.md)
