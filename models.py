#!/usr/bin/env python3
"""
数据库模型定义
"""

import json
import uuid
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from sqlalchemy import create_engine, Column, String, Text, DateTime, Boolean, Integer, ForeignKey, JSON
from sqlalchemy import MetaData, Table, inspect
from sqlalchemy.schema import CreateTable
from sqlalchemy.orm import sessionmaker, relationship, Session, declarative_base
from pydantic import BaseModel, Field

Base = declarative_base()

class User(Base):
    """用户模型"""
    __tablename__ = 'users'

    id = Column(Integer, primary_key=True)
    username = Column(String(50), unique=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    is_admin = Column(Boolean, default=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    tokens = relationship("Token", back_populates="user", cascade="all, delete-orphan")


class Token(Base):
    """Token模型"""
    __tablename__ = 'tokens'

    id = Column(Integer, primary_key=True)
    # 权限表单只传独立的公开身份，不以访问凭据作为对象版本。
    uid = Column(String(36), unique=True, index=True, nullable=False, default=lambda: str(uuid.uuid4()))
    token = Column(String(64), unique=True, nullable=False, default=lambda: str(uuid.uuid4()))
    name = Column(String(100), nullable=False)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False)
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    last_used = Column(DateTime, nullable=True)
    # 可选：绑定的模拟环境（为空表示未绑定，保持原有行为）
    environment_id = Column(Integer, ForeignKey('environments.id'), nullable=True)

    user = relationship("User", back_populates="tokens")
    app_permissions = relationship("AppPermission", back_populates="token", cascade="all, delete-orphan")
    environment = relationship("Environment", back_populates="tokens")


class Application(Base):
    """应用模型"""
    __tablename__ = 'applications'

    id = Column(Integer, primary_key=True)
    # 不可复用的身份标识：SQLite 删除后整数主键可能被新应用复用，在途调用写回时按 uid 核对
    uid = Column(String(36), unique=True, index=True, nullable=False, default=lambda: str(uuid.uuid4()))
    name = Column(String(50), unique=True, nullable=False)  # e.g., "WeChat"
    category = Column(String(50), nullable=False)  # e.g., "IM"
    display_name = Column(String(100), nullable=False)
    description = Column(Text)
    ai_notes = Column(Text, nullable=True)  # AI生成备注：对格式、风格等要求，样例数据等
    template = Column(JSON)  # 存储应用的动作和参数定义
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    permissions = relationship("AppPermission", back_populates="application", cascade="all, delete-orphan")
    logs = relationship("AuditLog", back_populates="application")


class AppPermission(Base):
    """应用权限关联表"""
    __tablename__ = 'app_permissions'

    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey('tokens.id'), nullable=False)
    application_id = Column(Integer, ForeignKey('applications.id'), nullable=False)

    token = relationship("Token", back_populates="app_permissions")
    application = relationship("Application", back_populates="permissions")


class AuditLog(Base):
    """审计日志"""
    __tablename__ = 'audit_logs'

    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey('tokens.id'), nullable=True)
    application_id = Column(Integer, ForeignKey('applications.id'), nullable=True)
    action = Column(String(100), nullable=False)
    parameters = Column(JSON)
    response = Column(JSON)
    ip_address = Column(String(45))
    timestamp = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    application = relationship("Application", back_populates="logs")


class Environment(Base):
    """模拟环境：一组共享同一背景提示词与共享记忆的 MCP 应用群体"""
    __tablename__ = 'environments'

    id = Column(Integer, primary_key=True)
    # 不可复用的身份标识：SQLite 整数主键可能被复用，在途调用按 uid 校验环境身份
    uid = Column(String(36), unique=True, index=True, nullable=False, default=lambda: str(uuid.uuid4()))
    # 版本：清空记忆或修改环境提示词后递增；组装上下文时记录，写回时核对
    version = Column(Integer, nullable=False, default=1)
    name = Column(String(100), unique=True, nullable=False)
    prompt = Column(Text, nullable=False)
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    tokens = relationship("Token", back_populates="environment")
    memories = relationship("EnvironmentMemory", back_populates="environment", cascade="all, delete-orphan")


class EnvironmentMemory(Base):
    """环境共享记忆：环境内一次工具调用的压缩输入与输出"""
    __tablename__ = 'environment_memories'

    id = Column(Integer, primary_key=True)
    environment_id = Column(Integer, ForeignKey('environments.id'), nullable=False, index=True)
    application_id = Column(Integer, ForeignKey('applications.id'), nullable=True)
    action = Column(String(100), nullable=False)
    input = Column(Text, nullable=True)
    output = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default='success')  # success / rejected
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    environment = relationship("Environment", back_populates="memories")


class PromptTemplate(Base):
    """提示词模板"""
    __tablename__ = 'prompt_templates'

    id = Column(Integer, primary_key=True)
    name = Column(String(100), unique=True, nullable=False)  # action_generation, response_simulation
    display_name = Column(String(200), nullable=False)
    description = Column(Text)
    template = Column(Text, nullable=False)  # 提示词模板内容
    variables = Column(JSON)  # 可用变量定义 [{"name": "prompt", "description": "用户输入的需求描述"}]
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class LLMConfig(Base):
    """大模型配置（支持多配置）"""
    __tablename__ = 'llm_config'

    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False, default='默认配置')  # 配置名称
    is_active = Column(Boolean, default=False)  # 是否启用（同一时间只能有一个启用）
    api_key = Column(String(500), nullable=True)  # API密钥（加密存储）
    api_base_url = Column(String(500), default='https://api.openai.com/v1')
    model_name = Column(String(100), default='gpt-4o-mini')
    enable_thinking = Column(Boolean, default=False)  # 是否启用thinking模式
    enable_stream = Column(Boolean, default=False)  # 是否启用stream模式
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


# Pydantic模型
class ActionParameter(BaseModel):
    """动作参数定义"""
    key: str
    type: str  # String, Integer, Boolean, Array, Object
    required: bool = False
    default: Optional[Any] = None
    description: Optional[str] = None
    options: Optional[List[Any]] = None  # 可选值列表


class Action(BaseModel):
    """动作定义"""
    name: str
    display_name: str
    description: Optional[str] = None
    parameters: List[ActionParameter] = []


class ApplicationTemplate(BaseModel):
    """应用模板"""
    name: str
    category: str
    display_name: str
    description: Optional[str] = None
    actions: List[Action] = []


class DatabaseManager:
    """数据库管理器"""

    def __init__(self, db_url: str = 'sqlite:///data/unimcp.db'):
        # 确保 data 目录存在
        import os
        db_dir = os.path.dirname(db_url.replace('sqlite:///', ''))
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)

        self.engine = create_engine(db_url, echo=False)
        self.SessionLocal = sessionmaker(bind=self.engine)

        # SQLite 默认不会为检查表结构的 SELECT 或 DDL 自动开启事务。
        # 必须在 create_all 首次检查前排队，避免多实例同时补列；失败则整体回滚。
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            Base.metadata.create_all(conn)
            self._migrate_llm_config_table(conn)
            self._migrate_environment_columns(conn)
            self._protect_permissions(conn)

    @staticmethod
    def _migrate_environment_columns(conn):
        run = conn.exec_driver_sql
        if 'environment_id' not in {c['name'] for c in inspect(conn).get_columns('tokens')}:
            run("ALTER TABLE tokens ADD COLUMN environment_id INTEGER")
        if 'version' not in {c['name'] for c in inspect(conn).get_columns('environments')}:
            run("ALTER TABLE environments ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
        run("UPDATE environments SET version = 1 WHERE version IS NULL OR version < 1")

        for table in ('environments', 'applications', 'tokens'):
            uid = next((c for c in inspect(conn).get_columns(table) if c['name'] == 'uid'), None)
            if uid is None:
                # SQLite 对已有行的表补 NOT NULL 列需要常量默认值，回填后用触发器拒绝空值。
                run(f"ALTER TABLE {table} ADD COLUMN uid VARCHAR(36) NOT NULL DEFAULT ''")

            index = f"ix_{table}_uid"
            owner = run("SELECT tbl_name FROM sqlite_master WHERE type = 'index' "
                        "AND name = ? COLLATE NOCASE", (index,)).scalar()
            if owner is not None:
                if owner.lower() != table:
                    raise RuntimeError(f"索引 {index} 被其他表占用，迁移已取消")
                # 必须是无条件、唯一、仅含 uid 的索引，不能只判断名称。
                existing = next(i for i in run(f"PRAGMA index_list({table})") if i[1].lower() == index)
                keys = [(c[2], c[4]) for c in run(f"PRAGMA index_xinfo({index})") if c[5]]
                if existing[1] != index or not existing[2] or existing[4] or keys != [('uid', 'BINARY')]:
                    run(f"DROP INDEX {index}")

            # 重复身份仅保留最早一行。正常 UID 在反复启动时不变。
            run(f"""UPDATE {table} SET uid = lower(hex(randomblob(16)))
                WHERE uid IS NULL OR trim(uid, char(9,10,11,12,13,32)) = ''
                   OR id NOT IN (SELECT min(id) FROM {table} GROUP BY uid)""")
            if uid is not None and uid['nullable']:
                DatabaseManager._require_uid(conn, table)
            run(f"CREATE UNIQUE INDEX IF NOT EXISTS {index} ON {table}(uid)")
            for op in ('INSERT', 'UPDATE OF uid'):
                run(f"""CREATE TRIGGER IF NOT EXISTS check_{table}_uid_{op.split()[0]}
                    BEFORE {op} ON {table}
                    WHEN trim(NEW.uid, char(9,10,11,12,13,32)) = ''
                    BEGIN SELECT RAISE(ABORT, 'uid required'); END""")

    @staticmethod
    def _require_uid(conn, name):
        """修复曾经补成可空列的旧库。兼容不支持 ALTER COLUMN 的 SQLite。"""
        run = conn.exec_driver_sql
        # 以实际旧表为准保留原字段和约束，单独保存显式索引及触发器。
        table = Table(name, MetaData(), autoload_with=conn)
        table.c.uid.nullable = False
        extra_ddl = run("""SELECT sql FROM sqlite_master WHERE tbl_name = ?
                          AND type IN ('index', 'trigger') AND sql IS NOT NULL""", (name,)).scalars().all()
        columns = ', '.join(conn.dialect.identifier_preparer.quote(c.name)
                            for c in table.columns if c.computed is None)
        run(f"CREATE TEMP TABLE uid_backup AS SELECT {columns} FROM {name}")
        run(f"DROP TABLE {name}")
        conn.execute(CreateTable(table))
        run(f"INSERT INTO {name} ({columns}) SELECT {columns} FROM temp.uid_backup")
        run("DROP TABLE temp.uid_backup")
        for ddl in extra_ddl:
            run(ddl)

    @staticmethod
    def _protect_permissions(conn):
        """清掉历史孤儿授权，并覆盖未启用外键的旧库和绕开 ORM 级联的删除。"""
        run = conn.exec_driver_sql
        for table, key in (('applications', 'application_id'), ('tokens', 'token_id')):
            run(f"DELETE FROM app_permissions WHERE NOT EXISTS "
                f"(SELECT 1 FROM {table} WHERE id = app_permissions.{key})")
            run(f"""CREATE TRIGGER IF NOT EXISTS cleanup_{table}_permissions
                AFTER DELETE ON {table}
                BEGIN DELETE FROM app_permissions WHERE {key} = OLD.id; END""")

    @staticmethod
    def _migrate_llm_config_table(conn):
        columns = {c['name'] for c in inspect(conn).get_columns('llm_config')}
        run = conn.exec_driver_sql
        if 'name' not in columns:
            run("ALTER TABLE llm_config ADD COLUMN name VARCHAR(100) DEFAULT '默认配置'")
        if 'is_active' not in columns:
            run("ALTER TABLE llm_config ADD COLUMN is_active BOOLEAN DEFAULT 0")
            run("UPDATE llm_config SET is_active = 1 WHERE id = (SELECT MIN(id) FROM llm_config)")

    def get_session(self) -> Session:
        """获取数据库会话"""
        return self.SessionLocal()

    def create_default_admin(self):
        """创建默认管理员账户和提示词模板"""
        from auth_utils import hash_password

        session = self.get_session()
        try:
            admin = session.query(User).filter_by(username='admin').first()
            if not admin:
                admin = User(
                    username='admin',
                    password_hash=hash_password('admin123'),
                    is_admin=True
                )
                session.add(admin)
                session.commit()
                print("Created default admin user (username: admin, password: admin123)")
        finally:
            session.close()

        # 创建默认提示词模板
        self.create_default_prompts()

    @staticmethod
    def _token_info(session, token_str):
        # 在同一条查询中固定 Token 与所绑定环境的身份；不在 commit 后重新加载对象。
        row = (session.query(Token, Environment.uid)
               .outerjoin(Environment, Environment.id == Token.environment_id)
               .filter(Token.token == token_str, Token.enabled.is_(True)).first())
        if row is None:
            return None
        token, env_uid = row
        return {
            'id': token.id, 'uid': token.uid, 'token': token.token,
            'name': token.name, 'user_id': token.user_id,
            'environment_id': token.environment_id, 'environment_uid': env_uid,
        }

    def validate_token(self, token_str: str) -> Optional[dict]:
        """验证 Token 并更新使用时间。"""
        with self.get_session() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            info = self._token_info(session, token_str)
            if info:
                session.query(Token).filter_by(id=info['id']).update(
                    {Token.last_used: datetime.now(timezone.utc)})
                session.commit()
            return info

    def resolve_request(self, token_str: str, category: str, name: str):
        """入口鉴权快照。路由与工具调用共用此次确认的身份，避免重新按路径解析到新对象。"""
        with self.get_session() as session:
            session.connection().exec_driver_sql("BEGIN")
            info = self._token_info(session, token_str)
            app = session.query(Application).filter_by(category=category, name=name, enabled=True).first()
            allowed = bool(info and app and session.query(AppPermission.id).filter_by(
                token_id=info['id'], application_id=app.id).first())
            return info, app, allowed

    def get_token_applications(self, token_str: str) -> List[Application]:
        """获取Token可访问的应用列表"""
        session = self.get_session()
        try:
            token = session.query(Token).filter_by(token=token_str, enabled=True).first()
            if not token:
                return []

            # 获取Token关联的应用
            apps = session.query(Application).join(AppPermission).filter(
                AppPermission.token_id == token.id,
                Application.enabled == True
            ).all()

            return apps
        finally:
            session.close()

    def get_application_by_path(self, category: str, name: str) -> Optional[Application]:
        """根据路径获取应用"""
        session = self.get_session()
        try:
            app = session.query(Application).filter_by(
                category=category,
                name=name,
                enabled=True
            ).first()
            return app
        finally:
            session.close()

    def log_action(self, token_id: Optional[int], app_id: Optional[int],
                   action: str, params: Dict, response: Dict, ip: Optional[str] = None,
                   *, token_uid=None, app_uid=None):
        """同一写事务记录使用时间和审计，避免日志指向同 ID 的重建对象。"""
        session = self.get_session()
        try:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            if token_uid is not None:
                updated = session.query(Token).filter_by(id=token_id, uid=token_uid).update(
                    {Token.last_used: datetime.now(timezone.utc)})
                if not updated:
                    token_id = None
            if app_uid is not None and not session.query(Application.id).filter_by(id=app_id, uid=app_uid).first():
                app_id = None
            log = AuditLog(
                token_id=token_id,
                application_id=app_id,
                action=action,
                parameters=params,
                response=response,
                ip_address=ip
            )
            session.add(log)
            session.commit()
        finally:
            session.close()

    def get_prompt_template(self, name: str) -> Optional[PromptTemplate]:
        """根据名称获取提示词模板"""
        session = self.get_session()
        try:
            template = session.query(PromptTemplate).filter_by(name=name, enabled=True).first()
            return template
        finally:
            session.close()

    def get_all_prompt_templates(self) -> List[PromptTemplate]:
        """获取所有提示词模板"""
        session = self.get_session()
        try:
            templates = session.query(PromptTemplate).all()
            return templates
        finally:
            session.close()

    def save_prompt_template(self, name: str, display_name: str, description: str,
                           template: str, variables: List[Dict[str, str]]) -> PromptTemplate:
        """保存或更新提示词模板"""
        session = self.get_session()
        try:
            existing = session.query(PromptTemplate).filter_by(name=name).first()
            if existing:
                existing.display_name = display_name
                existing.description = description
                existing.template = template
                existing.variables = variables
                existing.updated_at = datetime.now(timezone.utc)
                result = existing
            else:
                result = PromptTemplate(
                    name=name,
                    display_name=display_name,
                    description=description,
                    template=template,
                    variables=variables
                )
                session.add(result)

            session.commit()
            session.refresh(result)
            session.expunge(result)
            return result
        finally:
            session.close()

    def delete_prompt_template(self, name: str) -> bool:
        """删除提示词模板"""
        session = self.get_session()
        try:
            template = session.query(PromptTemplate).filter_by(name=name).first()
            if template:
                session.delete(template)
                session.commit()
                return True
            return False
        finally:
            session.close()

    def change_user_password(self, username: str, new_password: str) -> bool:
        """修改用户密码"""
        from auth_utils import hash_password

        session = self.get_session()
        try:
            user = session.query(User).filter_by(username=username).first()
            if user:
                user.password_hash = hash_password(new_password)
                user.updated_at = datetime.now(timezone.utc)
                session.commit()
                return True
            return False
        finally:
            session.close()

    def verify_user_password(self, username: str, password: str) -> bool:
        """验证用户密码"""
        from auth_utils import verify_password

        session = self.get_session()
        try:
            user = session.query(User).filter_by(username=username).first()
            if user:
                return verify_password(password, user.password_hash)
            return False
        finally:
            session.close()

    def reset_admin_password(self, new_password: str = 'admin123') -> bool:
        """重置管理员密码"""
        return self.change_user_password('admin', new_password)

    def get_llm_config(self) -> Optional[LLMConfig]:
        """获取当前启用的大模型配置"""
        session = self.get_session()
        try:
            # 优先获取启用的配置
            config = session.query(LLMConfig).filter_by(is_active=True).first()
            if not config:
                # 如果没有启用的，获取第一个配置并自动启用
                config = session.query(LLMConfig).first()
                if config:
                    config.is_active = True
                    session.commit()
            return config
        finally:
            session.close()

    def get_all_llm_configs(self) -> List[LLMConfig]:
        """获取所有大模型配置"""
        session = self.get_session()
        try:
            configs = session.query(LLMConfig).order_by(LLMConfig.created_at.desc()).all()
            return configs
        finally:
            session.close()

    def get_llm_config_by_id(self, config_id: int) -> Optional[LLMConfig]:
        """根据ID获取大模型配置"""
        session = self.get_session()
        try:
            config = session.query(LLMConfig).filter_by(id=config_id).first()
            return config
        finally:
            session.close()

    def create_llm_config(self, name: str, api_key: str, api_base_url: str,
                          model_name: str, enable_thinking: bool, enable_stream: bool) -> LLMConfig:
        """创建新的大模型配置"""
        session = self.get_session()
        try:
            # 如果是第一个配置，自动启用
            is_first = session.query(LLMConfig).count() == 0

            config = LLMConfig(
                name=name,
                is_active=is_first,
                api_key=api_key,
                api_base_url=api_base_url,
                model_name=model_name,
                enable_thinking=enable_thinking,
                enable_stream=enable_stream
            )
            session.add(config)
            session.commit()

            # 刷新并分离对象，避免 session 关闭后无法访问属性
            session.refresh(config)
            session.expunge(config)
            return config
        finally:
            session.close()

    def update_llm_config(self, config_id: int, name: str, api_key: Optional[str],
                          api_base_url: str, model_name: str,
                          enable_thinking: bool, enable_stream: bool) -> Optional[LLMConfig]:
        """更新大模型配置"""
        session = self.get_session()
        try:
            config = session.query(LLMConfig).filter_by(id=config_id).first()
            if not config:
                return None

            config.name = name
            if api_key is not None:
                config.api_key = api_key
            config.api_base_url = api_base_url
            config.model_name = model_name
            config.enable_thinking = enable_thinking
            config.enable_stream = enable_stream
            config.updated_at = datetime.now(timezone.utc)

            session.commit()
            # 刷新并分离对象，避免 session 关闭后无法访问属性
            session.refresh(config)
            session.expunge(config)
            return config
        finally:
            session.close()

    def delete_llm_config(self, config_id: int) -> bool:
        """删除大模型配置"""
        session = self.get_session()
        try:
            config = session.query(LLMConfig).filter_by(id=config_id).first()
            if not config:
                return False

            was_active = config.is_active
            session.delete(config)
            session.commit()

            # 如果删除的是启用的配置，自动启用第一个
            if was_active:
                first_config = session.query(LLMConfig).first()
                if first_config:
                    first_config.is_active = True
                    session.commit()

            return True
        finally:
            session.close()

    def activate_llm_config(self, config_id: int) -> bool:
        """启用指定的大模型配置（同时禁用其他配置）"""
        session = self.get_session()
        try:
            # 先禁用所有配置
            session.query(LLMConfig).update({LLMConfig.is_active: False})

            # 启用指定配置
            config = session.query(LLMConfig).filter_by(id=config_id).first()
            if not config:
                return False

            config.is_active = True
            session.commit()
            return True
        finally:
            session.close()

    def save_llm_config(self, api_key: Optional[str], api_base_url: str,
                       model_name: str, enable_thinking: bool, enable_stream: bool) -> LLMConfig:
        """保存或更新大模型配置（兼容旧API）"""
        session = self.get_session()
        try:
            config = session.query(LLMConfig).filter_by(is_active=True).first()
            if not config:
                config = session.query(LLMConfig).first()

            if config:
                # 更新现有配置
                if api_key is not None:
                    config.api_key = api_key
                config.api_base_url = api_base_url
                config.model_name = model_name
                config.enable_thinking = enable_thinking
                config.enable_stream = enable_stream
                config.updated_at = datetime.now(timezone.utc)
            else:
                # 创建新配置
                config = LLMConfig(
                    name='默认配置',
                    is_active=True,
                    api_key=api_key,
                    api_base_url=api_base_url,
                    model_name=model_name,
                    enable_thinking=enable_thinking,
                    enable_stream=enable_stream
                )
                session.add(config)

            session.commit()
            return config
        finally:
            session.close()

    def create_default_prompts(self):
        """创建默认提示词模板"""
        session = self.get_session()
        try:
            # 检查是否已存在默认模板
            if session.query(PromptTemplate).count() > 0:
                return

            # 动作生成提示词模板
            action_generation_template = """你是一个专业的MCP工具定义生成助手。请根据用户提供的应用信息生成JSON格式的动作定义。

目标应用信息：
- 应用分类：{category}
- 应用名称：{name}
- 应用显示名称：{display_name}
- 应用描述：{description}

要创建的动作，参考此处用户的要求设计：
{prompt}

请为"{display_name}"（{category}类应用）生成相应的MCP工具动作。根据应用类型和用户需求，设计能够实现具体功能的动作定义。

动作设计原则：
1. name: 使用snake_case命名，要准确反映动作功能（如：start_meeting, block_ip_address, query_firewall_status）
2. display_name: 使用简洁的中文名称，体现在{display_name}中的功能
3. description: 详细说明动作的功能和用途，要与{display_name}应用场景相符
4. parameters: 根据动作实际需求决定，可以有参数，也可以没有参数
5. key: 参数名要有实际指导意义，便于理解和调用
6. description: 参数说明要具体，包括数据格式、必要性等信息
7. default: 可选参数可以设置默认值，方便用户使用（如：duration_minutes默认60，page_size默认10等）

请生成符合以下格式的JSON数组，包含用户描述的所有动作：

[
  {{
    "name": "具体动作的英文名称，使用snake_case命名，要能准确表达动作功能",
    "display_name": "动作的中文显示名称，简洁明了",
    "description": "动作的详细描述，说明此动作在{display_name}中的具体功能和用途",
    "parameters": [
      {{
        "key": "参数的英文键名，使用snake_case，要能清楚表达参数含义",
        "type": "参数类型：String|Number|Boolean|Object|Array",
        "required": true,
        "description": "参数的详细说明，包括格式要求、取值范围等",
        "default": "可选字段，仅在required=false时使用，提供合理的默认值"
      }}
    ]
  }}
]

参考示例（防火墙管理）：
[
  {{
    "name": "check_firewall_health",
    "display_name": "查询防火墙健康状态",
    "description": "检查防火墙系统的运行状态和健康情况",
    "parameters": []
  }},
  {{
    "name": "block_ip_address",
    "display_name": "封禁IP地址",
    "description": "将指定IP地址加入防火墙黑名单进行封禁",
    "parameters": [
      {{
        "key": "ip_address",
        "type": "String",
        "required": true,
        "description": "要封禁的IP地址，格式如：192.0.2.100"
      }},
      {{
        "key": "duration_minutes",
        "type": "Number",
        "required": false,
        "default": 60,
        "description": "封禁时长（分钟），0表示永久封禁"
      }},
      {{
        "key": "reason",
        "type": "String",
        "required": false,
        "description": "封禁原因说明"
      }}
    ]
  }},
  {{
    "name": "unblock_ip_address",
    "display_name": "解封IP地址",
    "description": "将指定IP地址从防火墙黑名单中移除",
    "parameters": [
      {{
        "key": "ip_address",
        "type": "String",
        "required": true,
        "description": "要解封的IP地址"
      }}
    ]
  }},
  {{
    "name": "query_ip_block_status",
    "display_name": "查询IP封禁状态",
    "description": "查询指定IP地址的封禁状态和相关信息",
    "parameters": [
      {{
        "key": "ip_address",
        "type": "String",
        "required": true,
        "description": "要查询的IP地址"
      }}
    ]
  }}
]

要求：
1. 严格按照以上格式和原则生成
2. 根据用户描述的每个工具生成对应的动作
3. 只返回JSON数组，不要其他文字

请严格按照JSON格式返回，不要包含任何其他说明文字。"""

            # 响应模拟提示词模板
            response_simulation_template = """你是{app_display_name}系统的模拟器。

# 应用信息
- 分类: {app_category}
- 名称: {app_name}
- 显示名称: {app_display_name}
- 描述: {app_description}

# 用户特殊要求
{ai_notes}

# 调用信息
用户调用了 {action} 操作，参数如下：
{parameters}

# 动作完整定义
{action_definition}

# 任务要求
请生成一个真实的API响应结果（JSON格式）。响应应该：
1. 符合真实系统的响应格式
2. 包含合理的数据
3. 反映操作的成功或失败状态
4. 考虑应用描述中的业务场景
5. 考虑动作定义中的描述和参数要求
6. 如果用户提供了特殊要求，严格遵守这些要求

直接返回JSON，不要任何其他说明文字。"""

            # 创建模板
            action_template = PromptTemplate(
                name="action_generation",
                display_name="动作生成提示词",
                description="用于根据用户需求生成应用动作JSON定义的提示词模板",
                template=action_generation_template,
                variables=[
                    {"name": "prompt", "description": "用户输入的需求描述"},
                    {"name": "category", "description": "应用分类"},
                    {"name": "name", "description": "应用名称"},
                    {"name": "display_name", "description": "应用显示名称"},
                    {"name": "description", "description": "应用描述"}
                ]
            )

            response_template = PromptTemplate(
                name="response_simulation",
                display_name="响应模拟提示词",
                description="用于模拟MCP工具调用响应的提示词模板",
                template=response_simulation_template,
                variables=[
                    {"name": "app_category", "description": "应用分类（如：Security, IM, Network等）"},
                    {"name": "app_name", "description": "应用内部名称（如：WeChat, VirusTotal等）"},
                    {"name": "app_display_name", "description": "应用显示名称（如：企业微信、VirusTotal等）"},
                    {"name": "app_description", "description": "应用详细描述，说明其功能和用途"},
                    {"name": "ai_notes", "description": "用户对AI生成的特殊要求（格式、风格、样例数据等）"},
                    {"name": "action", "description": "动作名称"},
                    {"name": "parameters", "description": "调用参数JSON字符串"},
                    {"name": "action_definition", "description": "动作完整定义JSON字符串"}
                ]
            )

            session.add(action_template)
            session.add(response_template)
            session.commit()
            print("Created default prompt templates")
        finally:
            session.close()


# 全局数据库管理器实例
db_manager = DatabaseManager()
