from __future__ import annotations

import asyncio

import asyncpg

from config import get_settings


_pool: asyncpg.Pool | None = None


async def init_pool() -> asyncpg.Pool:
    global _pool

    if _pool is None:
        settings = get_settings()
        last_error: Exception | None = None

        for attempt in range(1, 11):
            try:
                _pool = await asyncpg.create_pool(
                    dsn=settings.postgres_dsn,
                    min_size=1,
                    max_size=10,
                    command_timeout=60,
                )
                break
            except Exception as exc:
                last_error = exc
                if attempt == 10:
                    raise
                await asyncio.sleep(min(attempt, 5))

        if _pool is None and last_error is not None:
            raise last_error

    return _pool


def get_pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Database pool has not been initialized.")
    return _pool


async def close_pool() -> None:
    global _pool

    if _pool is not None:
        await _pool.close()
        _pool = None
