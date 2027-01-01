#!/usr/bin/env python3
"""
UniMCPSim Version Information
"""

__version__ = "2.13.0-rc.6"
__version_info__ = (2, 13, 0, "rc", 6)

# Version history
VERSION_HISTORY = {
    "2.13.0-rc.6": {
        "date": "2027-01-02",
        "features": [
            "生成前在同一 SQLite 快照核对 Token、环境、应用和授权，读取背景与记忆后释放事务",
            "权限保存先取得写锁，校验对象 UID 并拒绝过期表单，删除对象同步清理授权",
            "迁移修复空值、重复身份和错误索引，串行处理并发初始化",
            "修复离线模型重载、记忆加载错误、覆盖应用统计和 MCP 客户端测试计数"
        ]
    },
    "2.13.0-rc.5": {
        "date": "2027-01-02",
        "features": [
            "复审 P1：应用/Token 不可复用身份（applications.uid、token 字符串核对），防删除重建 ID 复用串号",
            "复审 P1：写回短事务先取 SQLite 写锁后统一校验与插入；清空请求零记忆也原子递增版本",
            "复审 P1：Token 权限弹窗请求序号与一次性填充，加载完成前禁止保存",
            "复审 P1：创建 Token / 独立 PATCH / 权限 PUT 绑定路径同事务锁环境行校验，避免悬空绑定",
            "迁移中断恢复幂等化；测试与文档补齐；双时代全量迁移仍未合入，默认服务仍为 Legacy"
        ]
    },
    "2.13.0-rc.4": {
        "date": "2027-01-02",
        "features": [
            "修复评审阻塞 B1：单条记忆删除限定环境归属，跨环境 404；管理页忽略过期记忆列表响应",
            "修复评审阻塞 B2：记忆权限统一为应用存在且启用的有效授权；删除应用同事务清理环境记忆并防止 ID 复用串号",
            "修复评审阻塞 B3：环境 uid/version 身份机制，写回事务核对版本、Token 绑定与有效授权",
            "修复评审阻塞 B4：Token 环境绑定与应用授权同一次请求同一事务提交，列表加载失败不改绑定",
            "修正验收脚本统计口径与三处文档不准确描述；双时代全量迁移仍未合入，默认服务仍为 Legacy"
        ]
    },
    "2.13.0-rc.3": {
        "date": "2027-01-01",
        "features": [
            "新增轻量「模拟环境 Environment」MVP：环境名称/提示词、可选 Token 绑定、自动维护的共享记忆",
            "未绑定环境的老 Token 行为保持不变；绑定后同一 Token 的多个应用共享统一背景与记忆",
            "新增两张表 environments / environment_memories 与 tokens.environment_id（含旧库自动补列）",
            "新增模拟环境管理页与 API：一张表单卡片创建、示例提示词、记忆查看/删除/清空、Token 绑定环境下拉",
            "上下文预算阶段一：最近 10 条 + 最多 5 条关键词相关，单条约 500 Token，历史约 4000 上限",
            "双时代全量迁移仍未合入，默认服务继续使用 Legacy 协议"
        ]
    },
    "2.13.0-rc.2": {
        "date": "2026-12-30",
        "features": [
            "独立双时代 PoC 回归测试 35 项全部通过，生产入口仍使用 Legacy 协议",
            "清理文档、示例和分支历史中的敏感信息，用操作示意图替换旧截图",
            "已向 GitHub Support 提交旧 PR 引用清理请求，等待官方处理"
        ]
    },
    "2.13.0-rc.1": {
        "date": "2026-12-29",
        "features": [
            "双时代 PoC 预发布，默认服务保持 Legacy 协议行为",
            "官方 Python MCP SDK 2.4.1 独立验证通过 35 项测试，覆盖同一产品地址的握手与无状态请求",
            "记录 Legacy 演示环境与测试客户端的联调结果",
            "更新预置清单、架构图和迁移路线，生产入口尚未接入双时代 SDK"
        ]
    },
    "2.12.3": {
        "date": "2026-04-25",
        "features": [
            "修复应用管理和Token管理页面潜在XSS渲染风险",
            "修复提示词模板保存后SQLAlchemy对象脱离Session的问题",
            "修复Token创建成功弹窗展示错误MCP连接地址的问题",
            "增强Token权限更新校验，避免写入不存在的Token或应用权限",
            "修复应用名称唯一性校验与数据库约束不一致导致的500错误",
            "优化Docker镜像构建，支持可配置基础镜像和国内镜像源加速",
            "Docker Compose默认挂载data/logs目录，实现SQLite数据库和日志持久化",
            "新增GitHub Actions自动构建并发布GHCR镜像"
        ]
    },
    "2.12.2": {
        "date": "2025-12-13",
        "features": [
            "修复非localhost HTTP环境下剪贴板复制失败问题",
            "Token管理页面复制功能兼容性修复",
            "应用管理页面MCP配置复制功能兼容性修复",
            "添加document.execCommand回退方案支持旧浏览器和非安全上下文"
        ]
    },
    "2.12.1": {
        "date": "2025-12-13",
        "features": [
            "文档端口号统一更新（8080→9090, 8081→9091）",
            "更新架构文档LLMConfig模型（添加name、is_active字段说明）",
            "更新SVG架构图端口号"
        ]
    },
    "2.12.0": {
        "date": "2025-12-13",
        "features": [
            "日志页面无限滚动懒加载（每页20条，滚动到底部自动加载更多）",
            "日志一键清除功能（带确认对话框）",
            "日志按应用筛选（下拉框选择特定应用查看日志）",
            "日志总数显示"
        ]
    },
    "2.11.3": {
        "date": "2025-12-13",
        "features": [
            "测试脚本审计与修复（移除失效测试文件）",
            "修复test_ai_backend.py中应用名/动作名与初始化数据不一致问题",
            "更新CLAUDE.md文档（模拟器数量、端口、应用列表）",
            "更新tests/README.md移除legacy测试文件引用"
        ]
    },
    "2.11.2": {
        "date": "2025-12-13",
        "features": [
            "Playground支持DeepSeek R1等推理模型(reasoning_content)",
            "Playground配置热切换（实时切换LLM配置无需重启）",
            "修复中文输入法回车选词触发发送的问题",
            "增加max_tokens到4096，减少响应截断"
        ]
    },
    "2.11.1": {
        "date": "2025-12-13",
        "features": [
            "修复按钮禁用状态无视觉反馈的问题",
            "测试连接按钮在测试中显示禁用样式",
            "AI生成按钮在生成中显示禁用样式",
            "修复AI生成成功后按钮未恢复启用状态"
        ]
    },
    "2.11.0": {
        "date": "2025-12-12",
        "features": [
            "多LLM配置管理（预注册多个大模型配置）",
            "配置卡片列表展示，一键切换活跃配置",
            "配置热切换（跨进程自动同步，无需重启）",
            "增强JSON解析（支持多JSON对象、Extra data等格式问题）",
            "推理模型空响应智能提示（提示启用Stream模式）",
            "测试连接按钮禁用状态优化",
            "编辑配置时自动获取数据库中的API Key"
        ]
    },
    "2.10.1": {
        "date": "2025-12-12",
        "features": [
            "LLM配置页面UI优化（服务商下拉、压缩布局）",
            "支持10种主流大模型服务商快捷配置",
            "修复智谱等模型reasoning_content字段兼容",
            "修复动作生成未读取数据库LLM配置的问题",
            "简化.env.example配置示例"
        ]
    },
    "2.10.0": {
        "date": "2025-12-11",
        "features": [
            "OEM白标部署支持（移除厂商品牌标识）",
            "创建应用页面添加默认示例值（HoneyGuide-SOAR）",
            "智能生成提示词预填工具定义模板",
            "Docker容器化部署支持（含国内镜像加速）",
            "修复Token验证和SQLAlchemy对象比较问题"
        ]
    },
    "2.9.0": {
        "date": "2025-12-08",
        "features": [
            "MCP Playground 功能",
            "支持配置和测试任意 MCP Server",
            "大模型对话交互，自动调用 MCP 工具",
            "可编辑的系统提示词",
            "左右分栏布局：配置区 + 对话区",
            "实时显示工具调用过程和结果",
            "MCP 客户端实现（支持 SSE 格式响应）"
        ]
    },
    "2.8.2": {
        "date": "2025-11-08",
        "features": [
            "修复 README.md 中所有图片路径",
            "更新项目结构说明反映实际目录布局",
            "修正技术架构图路径 (docs/images/diagrams/)",
            "修正功能截图路径 (docs/images/screenshots/)",
            "确保文档中图片正确显示"
        ]
    },
    "2.8.1": {
        "date": "2025-11-08",
        "features": [
            "清理过时的数据库迁移脚本",
            "移除 migrate_prompt_templates.py (v2.4.0迁移)",
            "移除 update_action_generation_template.py (v2.5.0迁移)",
            "移除 verify_action_generation_consistency.py (v2.5.0验证)",
            "精简 README.md，移除过时的升级指南",
            "提升代码库可维护性"
        ]
    },
    "2.8.0": {
        "date": "2025-11-08",
        "features": [
            "应用配置导入导出功能",
            "支持导出全部应用或选择性导出",
            "导入前预览(新建/覆盖应用列表)",
            "自动识别同名应用并直接覆盖",
            "JSON格式验证和友好错误提示",
            "导出文件自动生成时间戳文件名",
            "导入后提醒用户手动设置Token权限"
        ]
    },
    "2.7.0": {
        "date": "2025-10-17",
        "features": [
            "完整的回归测试套件(前端/后端/MCP)",
            "自动化测试框架支持持续集成",
            "前端测试: 登录/密码/应用/Token管理",
            "后端测试: AI动作生成/响应模拟",
            "MCP测试: StreamableHTTP模式完整验证",
            "精简高效的测试策略(单应用验证系统功能)",
            "详细的测试文档和故障排查指南"
        ]
    },
    "2.6.0": {
        "date": "2025-10-17",
        "features": [
            "Web界面大模型配置管理",
            "数据库优先配置策略(数据库>环境变量)",
            "LLM配置测试连接功能",
            "API Key脱敏显示保护安全",
            "支持OpenAI兼容API(通义千问/DeepSeek等)",
            "配置即时生效无需重启",
            "新增LLMConfig数据表"
        ]
    },
    "2.5.0": {
        "date": "2025-01-17",
        "features": [
            "Toast通知系统替代浏览器alert",
            "应用名称URL安全字符验证(前后端)",
            "智能数据库初始化(尊重用户删除)",
            "Token权限手动绑定提醒",
            "AI动作生成按钮防重复点击",
            "优化response_simulation提示词模板(新增ai_notes字段)",
            "优化action_generation提示词模板(支持default字段)"
        ]
    },
    "2.4.3": {
        "date": "2025-09-30",
        "features": [
            "Optimized log detail modal with side-by-side layout",
            "Request parameters and response results displayed in parallel",
            "Increased JSON viewer height to 450px for better readability",
            "4-column basic info layout for efficient space usage"
        ]
    },
    "2.4.2": {
        "date": "2025-09-30",
        "features": [
            "Enhanced audit log modal with Monaco Editor for JSON display",
            "Fixed modal centering issue in logs page",
            "Improved application list sorting (newest first)",
            "Better UX with syntax highlighting and code folding"
        ]
    },
    "2.4.1": {
        "date": "2025-09-30",
        "features": [
            "Fixed AI prompt template to include action_definition variable",
            "Added database migration script for existing installations",
            "Improved AI response accuracy with complete action context",
            "Documentation updates for upgrade procedures"
        ]
    },
    "2.4.0": {
        "date": "2025-09-30",
        "features": [
            "Enhanced logging system with DEBUG mode support",
            "Comprehensive MCP protocol compliance (ping, notifications/initialized)",
            "Audit log enhancements (IP address tracking, detail modal)",
            "Fixed SQLAlchemy and datetime deprecation warnings",
            "Multi-level log files (all, error, debug) with auto-rotation",
            "Detailed tracking of MCP calls, AI calls, and tool calls"
        ]
    },
    "2.3.0": {
        "date": "2025-09-30",
        "features": [
            "Removed soar-mcp reference project (~4.1MB, 45K+ lines)",
            "Cleaned up temporary debug and utility scripts",
            "Removed unused database.db file",
            "Updated documentation to focus on UniMCPSim core",
            "Project codebase simplified and streamlined"
        ]
    },
    "2.2.0": {
        "date": "2025-09-30",
        "features": [
            "Centralized version management system",
            "Dynamic version display across all pages",
            "Version info in health check endpoint",
            "Version display on login page"
        ]
    },
    "2.1.0": {
        "date": "2025-09-30",
        "features": [
            "Enhanced token permission management with modal interface",
            "App details viewer with complete action information",
            "One-click MCP configuration generator",
            "Prompt template management system",
            "Unified navigation and footer components",
            "Batch permission settings with select all functionality"
        ]
    },
    "2.0.0": {
        "date": "2025-09-29",
        "features": [
            "Core MCP simulator fully functional",
            "9 pre-configured product simulators",
            "AI-enhanced response generation",
            "Web admin interface",
            "Token-based authentication"
        ]
    }
}

def get_version():
    """Get current version string"""
    return __version__

def get_version_info():
    """Get version tuple"""
    return __version_info__

def get_version_history():
    """Get version history"""
    return VERSION_HISTORY
