# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.13.0-rc.6] - 2027-01-02

### 环境隔离与授权一致性

- Legacy 入口固定 Token、环境和应用身份。生成前在显式 SQLite 读事务中重验身份、绑定和有效授权，读取背景与历史后释放事务。身份变化时终止调用。
- 授权保存、绑定、解绑与删除先取得写锁。管理页核对 UID 及打开表单时的授权和绑定，防止旧表单修改同 ID 重建的对象。**管理 API 有兼容性变化**，脚本须按[接口说明](docs/api.md#3-token-管理)传入身份字段。
- SQLite 启动迁移串行执行，修复三张表的空白、重复、可空 UID 和错误的唯一索引，清理孤儿授权并为删除添加清理触发器。
- 记忆写入不再改变环境修改时间。审计及记忆写入异常分别处理。覆盖应用数排除禁用 Token，记忆加载失败时禁用清空操作。
- 修复未启用 AI 时的模型配置重载，验收脚本严格匹配两位终端编号。Legacy 的 `resources/list` 返回空数组，客户端测试检查工具内层结果并区分错误与跳过。
- 增加双连接并发、迁移恢复、容量裁剪及浏览器乱序回归。[验证记录](docs/environments.md#9-验证)列出离线通过数和未执行的实时模型场景。

## [2.13.0-rc.5] - 2027-01-02

### 复审 P1 修复
- **B2 应用/Token 身份**：`applications` 新增不可复用 `uid`（旧库幂等补列+回填+唯一索引）；`record_memory` 新增 `app_uid` 并按请求开始时的应用 uid 核对，防删除重建后整数 ID 复用；Token 按 token 字符串核对，防 Token 删除重建后 ID 复用。
- **B3 并发事务边界**：写回改为单个短事务，先用无害 UPDATE 取得 SQLite 写锁，再做全部校验与插入（锁不跨 AI 调用）；编辑接口请求清空（即使 0 条记忆）也递增版本；版本递增改为数据库原子递增。
- **P1-3 Token 权限弹窗串号**：按请求序号把 Token/授权/应用/环境列表全部取到局部变量后一次性填充，加载完成前禁止保存；过期请求不修改表单也不打开弹窗。
- **P1-4 绑定并发删除窗口**：创建 Token、独立 PATCH、权限 PUT 三条环境绑定路径在同一事务内先加写锁确认环境存在再写入绑定。
- B1 遗留：环境记忆弹窗加载前清空旧列表并禁用清空按钮，只允许最新请求打开弹窗。
- 迁移中断恢复：补列 / uid 回填 / 唯一索引 / 版本有效性拆成每次启动都检查的幂等步骤；覆盖应用统计排除禁用/已删应用。
- 测试补齐：删除→同 ID 重建→重新授权仍丢弃在途写回、Token 重建校验、仅 uid 变化独立证明、编辑清空 0 记忆递增版本、写回确用身份与 app_uid、B4 提交失败整体回滚、rc.3 环境回填与索引中断恢复；移除恒真断言。
- 验收脚本：先排除技术失败再分类统计，业务拒绝需拒绝线索（不再仅凭 success=false），命名口径要求 PC-FIN-xx，存在跳过场景时默认退出码 2（`--allow-skip` 可接受离线运行）；文档口径与实现对齐。

## [2.13.0-rc.4] - 2027-01-02

### 评审阻塞项修复（B1~B4）
- **B1 记忆删除限定环境**：`delete_memory(env_id, memory_id)` 同时匹配环境 ID 与记忆 ID，跨环境或不存在返回 404；管理页忽略过期的异步记忆列表响应，避免切换环境竞态。
- **B2 有效应用权限与环境记忆清理**：记忆检索与写回统一使用「应用存在且启用」的有效授权查询；删除应用在同一事务清理其环境记忆，防止 SQLite 整数主键复用把旧记忆归入新应用；已删/禁用/撤权应用的在途调用不能写入记忆。
- **B3 环境身份与版本机制**：`environments` 新增不可复用的 `uid` 与递增的 `version`；清空记忆或修改提示词时递增版本；上下文组装记录 uid/版本，写回事务核对环境身份、当前 Token 绑定与有效应用授权，任一变化丢弃本次写回（主调用正常返回）。
- **B4 Token 绑定与授权原子更新**：`PUT /admin/api/tokens/<id>/apps` 一次请求同一事务同时更新环境绑定与授权，全部校验通过后才提交；未提交 `environment_id` 字段时保留原绑定；管理页环境列表加载失败时禁止修改绑定。
- 验收脚本统计口径修正：先排除技术失败，再分别统计有效样本、业务拒绝、实际执行与信息缺失，一致性要求三个应用都给出同一主机名；文档修正 Legacy/Modern 共用表述、`code >= 400` 写回口径与候选范围/窗口缩减描述。

## [2.13.0-rc.3] - 2027-01-01

### 模拟环境 Environment（轻量 MVP）
- 新增「模拟环境」概念：名称 + 环境提示词（自然语言）+ Token 可选绑定 + 自动维护的环境共享记忆。管理后台新增[模拟环境页](templates/environments.html)：一张表单卡片创建（含 5 个示例提示词下拉），列表显示调用数（记忆条数）、覆盖应用数、最近记忆条数、上下文 Token 量估算；记忆管理第一版提供编辑提示词、删除指定记忆、清空记忆三种操作，提示词大幅变更时提示是否同时清空记忆。
- 数据模型新增 `environments`、`environment_memories` 两张表与 `tokens.environment_id` 可空字段（旧库自动补列）；服务层见 `environment_service.py`。
- 绑定可选：未绑定环境的 Token 行为与之前完全一致（上下文不注入、不写记忆、无额外字段）；绑定后同一 Token 调用的多个应用注入统一环境提示词与共享记忆，客户端零改造（当前仅在默认 Legacy 服务路径实现，独立双时代 PoC 尚未接入）。
- 提示词组装顺序：系统级模拟要求 → 环境提示词 → 环境共享记忆 → 当前应用 → 动作定义 → 本次请求；环境块在自定义响应模板渲染后统一注入，旧模板无需新增变量。
- 记忆写回：直接保存压缩后的调用输入/输出（去 JSON 空白、大数组留样本+总数、重复大字段省略、敏感字段脱敏、截断标记），不额外调用 AI；不沉淀鉴权失败、参数解析失败、模型超时与无法解析结果；业务拒绝保存并标记「未执行」；记忆保存失败不影响本次调用。
- 上下文预算（阶段一）：最近 10 条 + 最多 5 条关键词相关历史（IP/主机名/域名/用户名/工单号/策略号字符串匹配，不引入向量库），单条约 500 Token、历史总预算约 4000，环境提示词建议 ≤ 2000（超出截断并标注），按模型窗口估算缩减（启发式，并非精确输出预留）；每环境记忆上限 1000 条。
- 未启用 AI 时，绑定环境的调用会明确返回 `environment_note` 说明「环境提示词与共享记忆未生效」，不建确定性生成器；Playground 仅增加按环境填入 Token 应用的验证辅助，不做全局切换器。
- 文档记录分阶段演进：滚动摘要（阶段二）与分层记忆（阶段三）本次未实现。双时代全量迁移仍未合入，生产默认仍为 Legacy。

## [2.13.0-rc.2] - 2026-12-30

### 协议验证与发布范围
- [独立双时代 PoC](poc/dual-era-sdk/README.md) 的 35 项回归测试全部通过，覆盖 Legacy 握手与会话隔离、Modern 无状态请求、动态工具和权限校验。
- 本次仍为预发布。双时代实现尚未完整合入生产入口，默认服务和 Docker 部署继续使用 Legacy，握手返回的 `protocolVersion` 仍为 `2025-06-18`。

### 敏感信息清理
- 清理文档、测试样例和配置示例中的环境标识与凭据痕迹，用通用操作示意图替换旧截图。已撤销并轮换受影响的令牌。
- 已改写开发分叉的三个分支历史并完成复扫。GitHub Support 工单 `#5231631` 已提交，涉及开发分叉 4 条、上游 36 条旧 PR 引用，共 40 条，仍待 GitHub 官方处理。

## [2.13.0-rc.1] - 2026-12-29

### 双时代协议验证（预发布）
- 新增 [独立 PoC](poc/dual-era-sdk/README.md)，使用官方 Python MCP SDK 低层 Server。锁定 mcp 与 mcp-types 2.4.1 的环境中，35 项测试全部通过，包括 PoC-01 至 PoC-12 和 SDK 版本检查。
- 同一产品 URL 按请求开场分流，验证 Legacy（2024-11-05、2025-06-18、2025-11-25）握手与 Modern（2026-07-28）无状态请求，覆盖同名工具隔离、Token 权限、会话并发、请求头和错误码。2024-11-05 用例模拟客户端 POST 报文。
- 梳理 [2026-07-28 协议变化](https://modelcontextprotocol.io/specification/2026-07-28/changelog)。Modern 取消初始化握手和协议会话，改为逐请求声明版本与能力。服务端必须提供 `server/discover`，客户端可直接调用。记录结果类型、缓存提示、订阅、Tasks 扩展与 MRTR 的迁移要求。

### 演示联调与文档
- Legacy 演示环境已通过客户端连接测试、实际 `tools/call` 和工作流只读调用。验证范围仅限 Legacy 服务。
- 更新 README、架构图、PoC 验收记录及 Docker 使用说明，按初始化脚本核对 10 个预置应用和 38 个动作。统一项目版本及握手中的服务版本。

### 尚未完成
- 默认服务沿用 v2.12.3 的 Flask / JSON-RPC 逻辑，`protocolVersion` 仍为 `2025-06-18`。双时代 PoC 使用内存数据和模拟生成器，尚未合入生产。后续需完成协议与引擎解耦、安全与生成可靠性改造、客户端回归及交付验证。

## [2.12.3] - 2026-04-25

### 新增
- 新增 GitHub Actions Docker 发布流程，支持推送 `main` 或 `v*` 标签时自动构建并发布 GHCR 镜像。
- Dockerfile 支持 `PYTHON_IMAGE` 构建参数，内网环境可复用已有基础镜像（如 `python:3.11-slim`）加速构建。
- Dockerfile 支持 `USE_CHINA_MIRRORS=true`，用于启用国内 apt / PyPI 镜像源。

### 变更
- Docker Compose 默认挂载 `./data:/app/data` 和 `./logs:/app/logs`，SQLite 数据库和日志可随容器升级持久化。
- Docker Compose 改为可选读取 `.env`，避免目标环境缺少 `.env` 时被 Docker 创建成目录。
- Dockerfile 使用 OCI 镜像标签，并清空自定义基础镜像继承来的 ENTRYPOINT，避免复用基础镜像时启动错误服务。
- 启动脚本中的 MCP 地址提示改为真实产品端点格式：`/<Category>/<Product>?token=<token>`。

### 修复
- 修复应用管理和 Token 管理页面中应用/动作元数据直接拼接 `innerHTML` 带来的潜在 XSS 风险。
- 修复提示词模板保存后返回已脱离 Session 的 SQLAlchemy 对象，可能导致接口 500 的问题。
- 修复 Token 创建成功弹窗展示不存在的 `/mcp?token=...` 连接地址的问题。
- 修复 Token 权限更新缺少 Token / 应用 ID 校验，可能写入无效权限记录的问题。
- 修复应用名称唯一性校验与数据库约束不一致，导致重复名称创建时返回 500 的问题。
- 调整敏感管理写接口权限装饰器，和项目现有管理员操作语义保持一致。
- `.dockerignore` 排除 `.env` / `.env.*`，避免本地密钥进入镜像构建上下文。

## [2.12.2] - 2025-12-13

### Fixed
- Fixed clipboard copy failure in non-localhost HTTP environments (navigator.clipboard API requires secure context)
- Token management page copy function now works via IP address access
- App management page MCP config copy function now works via IP address access

### Added
- Fallback copy mechanism using document.execCommand for legacy browsers and non-secure contexts

## [2.12.1] - 2025-12-13

### Changed
- Unified port numbers in documentation (8080→9090, 8081→9091)
- Updated architecture documentation with LLMConfig model changes (added name, is_active fields)
- Updated SVG architecture diagram port numbers

## [2.12.0] - 2025-12-13

### Added
- Audit logs page infinite scroll lazy loading
  - Default 20 logs per page, auto-load more when scrolling to bottom
  - Loading indicator and "all loaded" status display
  - Total log count display in header
- One-click clear all logs feature
  - Confirmation dialog to prevent accidental deletion
  - Shows deleted count after clearing
- Filter logs by application
  - Dropdown selector to filter logs by specific app
  - Supports lazy loading with filter applied

## [2.11.2] - 2025-12-13

### Added
- Playground support for DeepSeek R1 and other reasoning models
  - Preserve `reasoning_content` field in conversation history
  - Required for multi-turn conversations with DeepSeek-reasoner
- Playground hot config switching (real-time LLM config reload)

### Fixed
- Chinese IME (Input Method Editor) Enter key triggering message send
  - Now correctly uses `isComposing` check to avoid premature send during character selection
- Increased `max_tokens` from 1000 to 4096 to reduce response truncation

## [2.11.1] - 2025-12-13

### Fixed
- Button disabled state now has visual feedback (opacity, cursor change)
- "Test Connection" button in LLM config page shows disabled state during testing
- "Auto Generate Actions" button in apps page shows disabled state during AI generation
- Fixed AI generate button not re-enabled after successful generation

## [2.11.0] - 2025-12-12

### Added
- Multi-LLM configuration management
  - Pre-register multiple LLM configurations for different providers/models
  - Card list view displaying all configs with active indicator
  - Add/edit/delete configurations via modal dialog
  - One-click activation to switch between configs
  - Auto-enable first config when only one exists
- Hot config switching across processes
  - MCP Server automatically detects config changes from database
  - No server restart required when switching LLM configs
- Enhanced JSON response parsing
  - Support for multiple JSON objects (extract first valid object)
  - Handle "Extra data" format issues from some LLM providers
  - Better markdown code block cleanup

### Fixed
- SQLAlchemy session error when updating LLM config (`Instance not bound to Session`)
- Test connection now uses correct API Key from specific config (not just active config)
- API Key not updated when unchanged (masked format detection)
- Empty response hint for reasoning models (suggest enabling Stream mode)

### Changed
- Test connection button shows "Testing..." and disabled state during request
- Improved error messages with model name and stream status for debugging

## [2.10.1] - 2025-12-12

### Added
- LLM configuration page UI enhancements
  - Provider dropdown with 10 mainstream LLM services (OpenAI, Aliyun Bailian, Zhipu AI, DeepSeek, Moonshot, Doubao, SiliconFlow, Google Gemini, Ollama)
  - Auto-fill API Base URL when selecting provider
  - Compact two-column layout (Provider+URL, API Key+Model, Thinking+Stream)
  - Collapsible configuration help section

### Fixed
- Fixed `generate_actions_with_ai()` not reading database LLM configuration
- Fixed Zhipu GLM models (e.g., glm-4.6) returning empty response in test connection
  - Added support for `reasoning_content` field in both stream and non-stream modes
- Increased max_tokens to 100 for more complete test responses

### Changed
- Simplified `.env.example` with LLM configs commented out (Web UI recommended)

## [2.10.0] - 2025-12-11

### Added
- OEM white-label deployment support
  - Removed vendor branding from navigation and footer
  - Configurable branding via OEM branch
- Default example values in create app modal
- Smart AI prompt pre-fill with tool definition template
- Docker containerization support
  - Dockerfile with China mirror acceleration
  - docker-compose.yml for easy deployment
  - UTF-8 locale settings for OpenEuler compatibility

### Fixed
- Token validation and SQLAlchemy object comparison issues
- UnicodeDecodeError on OpenEuler containers

## [2.9.0] - 2025-12-08

### Added
- MCP Playground feature for testing MCP Servers interactively
  - New "Playground" menu item in admin navigation
  - Left-right split layout (40% config / 60% chat)
  - Editable system prompt with Monaco Editor
  - MCP Server configuration editor (JSON format)
  - Test connection button to verify MCP Server and list tools
  - Real-time tool list display after successful connection
- AI-powered chat interface with function calling
  - Automatic tool invocation based on user requests
  - Tool call and result display in conversation
  - Conversation history management (clear/reset)
- MCP Client implementation (`mcp_client.py`)
  - Support for `initialize`, `tools/list`, `tools/call` methods
  - SSE (Server-Sent Events) response parsing
  - Error handling and timeout control
- Playground Service (`playground_service.py`)
  - Session management for multiple users
  - Integration with existing LLM configuration
  - Automatic tool execution loop (max 10 iterations)
- New API endpoints
  - `GET /admin/playground` - Playground page
  - `POST /admin/api/playground/test` - Test MCP connection
  - `POST /admin/api/playground/chat` - Send chat message
  - `POST /admin/api/playground/clear` - Clear conversation
  - `GET /admin/api/playground/history` - Get conversation history
  - `GET /admin/api/playground/system-prompt` - Get default system prompt

### Changed
- Navigation bar updated to include Playground menu item
- Admin server now imports and uses playground_service

## [2.6.0] - 2025-10-17

### Added
- Web-based LLM configuration management interface
  - New "大模型配置" menu item in admin navigation
  - User-friendly form for configuring OpenAI-compatible APIs
  - API Key masking for security (displays as `sk-xxx***xxx`)
  - Test connection feature with "你是谁?" test message
  - Real-time response display with duration metrics
- Database-first configuration strategy
  - New `llm_config` table for persistent storage
  - Priority: Database config > `.env` environment variables
  - Backward compatible with existing `.env` configuration
- LLM configuration API endpoints
  - `GET /admin/api/llm-config` - Retrieve current configuration
  - `POST /admin/api/llm-config` - Save/update configuration
  - `POST /admin/api/llm-config/test` - Test connection with live request
- Automatic configuration reload
  - AI generator reloads config after saving
  - No server restart required for changes to take effect

### Changed
- `AIResponseGenerator` now loads config from database first, falls back to environment variables
- Admin server now includes LLM config page route (`/admin/llm-config`)
- Database schema expanded with `LLMConfig` model

### Fixed
- Configuration changes now apply immediately without restart
- API Key security improved with masking in UI and API responses

## [2.5.0] - 2025-01-17

### Added
- Toast notification system replacing browser alerts for better UX
- URL-safe app name validation (frontend & backend)
  - Category and name fields now enforce `^[a-zA-Z0-9_-]+$` pattern
  - Length validation (2-50 characters)
  - Clear error messages for invalid input
- Smart database initialization logic
  - Checks application count before initialization
  - Respects user deletions (prevents re-import)
  - One-time initialization on first run
- Token permission reminder after app creation
  - Guides users to manually bind token permissions
  - Explicit authorization workflow

### Changed
- AI action generation button now disables during API call to prevent double-clicks
- App creation success message now includes permission binding reminder
- Database initialization script updated with current schema (including ai_notes field)
- Optimized action_generation prompt template with default field support
  - Added principle #7 for default values in optional parameters
  - Parameter definitions now support "default" field (e.g., duration_minutes=60, page_size=10)
  - Improved AI-generated action quality with better parameter defaults

### Fixed
- Issue where deleted apps would be re-imported on server restart
- Improved user feedback when creating applications

## [2.4.3] - 2025-01-15

### Added
- `ai_notes` field to Application model for AI generation context
- Three-column layout in create app modal (基本信息 | 动作定义 | AI辅助生成)
- Enhanced AI prompt templates with full application context

### Changed
- Redesigned create app modal with improved UI/UX
- Optimized prompt templates to provide more context to AI

### Fixed
- AI call error responses now properly returned instead of being masked
- DateTime deprecation warnings resolved

## [2.4.0] - 2025-01-10

### Added
- Stream mode support for AI API calls (required by models like qwq-32b)
- `.env.example` template file
- `OPENAI_ENABLE_THINKING` configuration option
- `OPENAI_STREAM` configuration option

### Changed
- AI thinking mode now disabled by default to prevent JSON parsing issues
- Enhanced error handling for AI API calls

## [2.3.0] - 2024-12-20

### Added
- Enhanced logging system with three log files (all/error/debug)
- DEBUG mode for detailed diagnostic information
- MCP call logging with duration and token usage
- Authentication failure logging
- Tool call logging

### Changed
- Improved log organization with automatic rotation (10MB per file, 5 backups)
- Enhanced security logging (only first 8 chars of tokens in INFO mode)

## [2.2.0] - 2024-12-15

### Added
- Token permission management with visual modal interface
- Batch operations for token permissions (全选/取消全选)
- App details viewer with clickable app names
- One-click MCP configuration generator
- Copy to clipboard functionality

### Changed
- Token list now shows count of authorized apps
- Improved token management UI/UX

## [2.1.0] - 2024-12-10

### Added
- Prompt template management system
- Template editor with Monaco editor integration
- System variable support in templates
- Unified navigation and footer components

### Changed
- Improved admin interface consistency
- Enhanced CSS styling with modern design

## [2.0.0] - 2024-09-29

### Added
- Direct product-specific endpoints (e.g., `/IM/WeChat?token=xxx`)
- Cherry Studio integration support with screenshots
- Application creation examples in documentation

### Changed
- Removed generic `/mcp` endpoint in favor of product-specific endpoints
- Consolidated all documentation into README.md
- Improved Web management interface

### Removed
- Generic MCP endpoint (breaking change)

## [1.0.0] - 2024-09-28

### Added
- Initial release
- 9 pre-configured product simulators
  - VirusTotal, ThreatBook, QingTengHIDS (Security)
  - WeChat Work, Tencent Meeting (Communication)
  - Jira (Ticketing)
  - Huawei Switch, Cisco Router (Network)
  - Sangfor (Firewall)
- Full MCP protocol support
- Web admin interface (Flask-based)
- MCP server (FastMCP-based)
- Token-based authentication
- AI-enhanced response generation
- SQLite database with SQLAlchemy ORM
- Comprehensive test coverage

[Unreleased]: https://github.com/flagify-com/UniMCPSim/compare/v2.11.2...HEAD
[2.11.2]: https://github.com/flagify-com/UniMCPSim/compare/v2.11.1...v2.11.2
[2.11.1]: https://github.com/flagify-com/UniMCPSim/compare/v2.11.0...v2.11.1
[2.11.0]: https://github.com/flagify-com/UniMCPSim/compare/v2.10.1...v2.11.0
[2.10.1]: https://github.com/flagify-com/UniMCPSim/compare/v2.10.0...v2.10.1
[2.10.0]: https://github.com/flagify-com/UniMCPSim/compare/v2.9.0...v2.10.0
[2.9.0]: https://github.com/flagify-com/UniMCPSim/compare/v2.6.0...v2.9.0
[2.6.0]: https://github.com/flagify-com/UniMCPSim/compare/v2.5.0...v2.6.0
[2.5.0]: https://github.com/flagify-com/UniMCPSim/compare/v2.4.3...v2.5.0
[2.4.3]: https://github.com/flagify-com/UniMCPSim/compare/v2.4.0...v2.4.3
[2.4.0]: https://github.com/flagify-com/UniMCPSim/compare/v2.3.0...v2.4.0
[2.3.0]: https://github.com/flagify-com/UniMCPSim/compare/v2.2.0...v2.3.0
[2.2.0]: https://github.com/flagify-com/UniMCPSim/compare/v2.1.0...v2.2.0
[2.1.0]: https://github.com/flagify-com/UniMCPSim/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/flagify-com/UniMCPSim/compare/v1.0.0...v2.0.0
[1.0.0]: https://github.com/flagify-com/UniMCPSim/releases/tag/v1.0.0
