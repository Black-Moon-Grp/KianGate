from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from server.config import settings


class Base(DeclarativeBase):
    pass


settings.data_path.mkdir(parents=True, exist_ok=True)

engine = create_async_engine(
    settings.db_url,
    echo=False,
    connect_args={"check_same_thread": False, "timeout": 30},
)


@event.listens_for(engine.sync_engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.close()


AsyncSessionLocal = async_sessionmaker(
    bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
)


async def get_db():
    async with AsyncSessionLocal() as session:
        yield session


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        cols = (await conn.execute(text("PRAGMA table_info(client_accounts)"))).fetchall()
        col_names = {c[1] for c in cols}
        if "token_hash" not in col_names:
            await conn.execute(text("ALTER TABLE client_accounts ADD COLUMN token_hash VARCHAR(128)"))
            await conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_client_accounts_token_hash ON client_accounts (token_hash)"))
        for col, col_type in [
            ("token_enc", "TEXT"),
            ("active_device_id", "VARCHAR(128)"),
            ("active_session_id", "VARCHAR(128)"),
            ("active_session_at", "DATETIME"),
        ]:
            if col not in col_names:
                await conn.execute(text(f"ALTER TABLE client_accounts ADD COLUMN {col} {col_type}"))
