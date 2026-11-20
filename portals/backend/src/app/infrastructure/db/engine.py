from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.infrastructure.config.settings import Settings, get_settings

_engine: AsyncEngine | None = None


def get_engine(settings: Settings | None = None) -> AsyncEngine:
    global _engine

    resolved_settings = settings or get_settings()
    if _engine is None:
        _engine = _build_engine(resolved_settings)
    return _engine


async def dispose_engine() -> None:
    global _engine

    if _engine is None:
        _clear_session_factory_cache()
        return

    engine = _engine
    _engine = None
    _clear_session_factory_cache()
    try:
        await engine.dispose()
    except RuntimeError:
        engine.sync_engine.dispose()


def create_database_engine(
    settings: Settings,
    *,
    database_url: str | URL | None = None,
    use_null_pool: bool | None = None,
) -> AsyncEngine:
    """Create a bounded engine for API, worker and trusted operator adapters."""

    engine_kwargs: dict[str, object] = {
        "echo": settings.db_echo,
        "pool_pre_ping": True,
        "connect_args": {
            "statement_cache_size": 0,
            "timeout": float(settings.db_connect_timeout_seconds),
            "command_timeout": float(settings.db_statement_timeout_ms) / 1000,
            "server_settings": {
                "search_path": settings.database_schema,
                "statement_timeout": f"{settings.db_statement_timeout_ms}ms",
            },
        },
    }
    resolved_null_pool = settings.app_env == "test" if use_null_pool is None else use_null_pool
    if resolved_null_pool:
        engine_kwargs["poolclass"] = NullPool
    else:
        engine_kwargs.update(
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=float(settings.db_pool_timeout_seconds),
        )
    return create_async_engine(database_url or settings.database_url, **engine_kwargs)


def _build_engine(settings: Settings) -> AsyncEngine:
    return create_database_engine(settings)


def _clear_session_factory_cache() -> None:
    try:
        from app.infrastructure.db.session import clear_session_factory
    except ImportError:
        return
    clear_session_factory()
