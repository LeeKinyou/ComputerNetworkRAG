"""数据层：异步引擎、会话工厂与建表入口。lite 档默认 SQLite，hybrid 档可切 PostgreSQL。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import event, inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.models import Base


def enable_sqlite_foreign_keys(engine: AsyncEngine) -> None:
    """SQLite 默认关闭外键约束且采用回滚日志，开启外键与 WAL 降低并发读写锁冲突。"""
    if engine.dialect.name != "sqlite":
        return

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


def _database_url() -> str:
    if settings.db_backend.lower() == "sqlite":
        return f"sqlite+aiosqlite:///{settings.sqlite_path}"
    dsn = settings.db_postgres_dsn.strip()
    if not dsn:
        raise RuntimeError("DB_BACKEND=postgresql 但未配置 DB_POSTGRES_DSN")
    if dsn.startswith("postgresql://"):
        dsn = "postgresql+asyncpg://" + dsn[len("postgresql://") :]
    elif dsn.startswith("postgres://"):
        dsn = "postgresql+asyncpg://" + dsn[len("postgres://") :]
    return dsn


settings.ensure_runtime()

_is_sqlite = settings.db_backend.lower() == "sqlite"
_engine_kwargs: dict = {
    "echo": False,
    "pool_pre_ping": True,
    "connect_args": {"timeout": settings.db_sqlite_busy_timeout_ms / 1000} if _is_sqlite else {},
}
if not _is_sqlite:
    _engine_kwargs["pool_size"] = max(1, settings.db_postgres_pool_size)
    _engine_kwargs["max_overflow"] = max(0, settings.db_postgres_max_overflow)

engine = create_async_engine(_database_url(), **_engine_kwargs)
enable_sqlite_foreign_keys(engine)

SessionFactory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_columns)
        await conn.run_sync(_sync_run_owner)
    await seed_if_empty()


def _ensure_columns(connection) -> None:
    """轻量迁移：create_all 不会给已有表补列，旧演示库在这里就地补齐。"""
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    if "questions" in tables:
        columns = {column["name"] for column in inspector.get_columns("questions")}
        if "image_url" not in columns:
            connection.execute(text("ALTER TABLE questions ADD COLUMN image_url VARCHAR(300)"))
    if "runs" in tables:
        columns = {column["name"] for column in inspector.get_columns("runs")}
        if "user_key" not in columns:
            connection.execute(
                text("ALTER TABLE runs ADD COLUMN user_key VARCHAR(64) DEFAULT 'demo_user'")
            )
    if "chat_sessions" in tables:
        columns = {column["name"] for column in inspector.get_columns("chat_sessions")}
        if "user_key" not in columns:
            connection.execute(
                text(
                    "ALTER TABLE chat_sessions ADD COLUMN user_key VARCHAR(64) DEFAULT 'demo_user'"
                )
            )
    if "submission_items" in tables:
        columns = {column["name"] for column in inspector.get_columns("submission_items")}
        if "image_paths" not in columns:
            connection.execute(text("ALTER TABLE submission_items ADD COLUMN image_paths TEXT DEFAULT ''"))
    if "documents" in tables:
        columns = {column["name"] for column in inspector.get_columns("documents")}
        if "graph_topic" not in columns:
            connection.execute(
                text("ALTER TABLE documents ADD COLUMN graph_topic VARCHAR(120) DEFAULT ''")
            )
        if "graph_status" not in columns:
            connection.execute(
                text("ALTER TABLE documents ADD COLUMN graph_status VARCHAR(16) DEFAULT 'idle'")
            )
        if "graph_error" not in columns:
            connection.execute(
                text("ALTER TABLE documents ADD COLUMN graph_error VARCHAR(200) DEFAULT ''")
            )
    if "document_concepts" in tables:
        columns = {column["name"] for column in inspector.get_columns("document_concepts")}
        if "group_name" not in columns:
            connection.execute(
                text("ALTER TABLE document_concepts ADD COLUMN group_name VARCHAR(80) DEFAULT ''")
            )
        if "node_kind" not in columns:
            connection.execute(
                text(
                    "ALTER TABLE document_concepts ADD COLUMN node_kind VARCHAR(16) DEFAULT 'concept'"
                )
            )


def _sync_run_owner(connection) -> None:
    """早期版本允许 run 的 user_key 与会话归属不一致，这里统一以会话归属为准。

    幂等：只改不一致的行；会话缺失的 run 保持原值，不会被误判给默认身份。
    """
    inspector = inspect(connection)
    if {"runs", "chat_sessions"} - set(inspector.get_table_names()):
        return
    connection.execute(
        text(
            """
            UPDATE runs
            SET user_key = (
                SELECT chat_sessions.user_key FROM chat_sessions
                WHERE chat_sessions.id = runs.session_id
            )
            WHERE EXISTS (
                SELECT 1 FROM chat_sessions WHERE chat_sessions.id = runs.session_id
            )
            AND user_key <> (
                SELECT chat_sessions.user_key FROM chat_sessions
                WHERE chat_sessions.id = runs.session_id
            )
            """
        )
    )


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionFactory() as session:
        yield session


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """后台任务（Agent 执行）使用的独立事务上下文。"""
    async with SessionFactory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def shutdown_db() -> None:
    await engine.dispose()


from app.seed import seed_if_empty  # noqa: E402  (避免 models 与 seed 循环导入)
