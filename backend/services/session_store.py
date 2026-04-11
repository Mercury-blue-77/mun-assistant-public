from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from asyncpg import Record

from config import DEFAULT_CONTEXT_FILE
from db import get_pool


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _load_seed_context(path: Path = DEFAULT_CONTEXT_FILE) -> dict[str, Any]:
    if not path.exists():
        return {
            "canada_position": "",
            "bloc_positions": {},
            "key_arguments": [],
            "additional_context": "",
        }

    return json.loads(path.read_text(encoding="utf-8"))


def _merge_context(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merged[key] = {**base[key], **value}
        else:
            merged[key] = value
    return merged


def _coerce_json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


async def init_db() -> None:
    pool = get_pool()
    seed_context = _load_seed_context()

    async with pool.acquire() as conn:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                started_at TIMESTAMPTZ NOT NULL,
                ended_at TIMESTAMPTZ,
                full_transcript TEXT NOT NULL DEFAULT '',
                diarized_transcript JSONB NOT NULL DEFAULT '{}'::jsonb,
                session_context JSONB NOT NULL DEFAULT '{}'::jsonb
            );

            CREATE TABLE IF NOT EXISTS transcript_chunks (
                id BIGSERIAL PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                received_at TIMESTAMPTZ NOT NULL,
                text TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS insights (
                id BIGSERIAL PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                generated_at TIMESTAMPTZ NOT NULL,
                insight_json JSONB NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_context (
                id SMALLINT PRIMARY KEY,
                context_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                updated_at TIMESTAMPTZ NOT NULL
            );
            """
        )

        await conn.execute(
            """
            INSERT INTO app_context (id, context_json, updated_at)
            VALUES (1, $1::jsonb, $2)
            ON CONFLICT (id) DO NOTHING
            """,
            json.dumps(seed_context),
            _utcnow(),
        )


async def create_session(session_id: str, session_context: dict[str, Any]) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO sessions (id, started_at, session_context)
            VALUES ($1, $2, $3::jsonb)
            """,
            session_id,
            _utcnow(),
            json.dumps(session_context),
        )


async def end_session(session_id: str, full_transcript: str) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE sessions
            SET ended_at = $2, full_transcript = $3
            WHERE id = $1
            """,
            session_id,
            _utcnow(),
            full_transcript,
        )


async def save_diarized_transcript(session_id: str, diarized_transcript: dict[str, Any]) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE sessions
            SET diarized_transcript = $2::jsonb
            WHERE id = $1
            """,
            session_id,
            json.dumps(diarized_transcript),
        )


async def save_chunk(session_id: str, text: str) -> None:
    if not text.strip():
        return

    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO transcript_chunks (session_id, received_at, text)
            VALUES ($1, $2, $3)
            """,
            session_id,
            _utcnow(),
            text,
        )


async def save_insight(session_id: str, insight_json: dict[str, Any]) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO insights (session_id, generated_at, insight_json)
            VALUES ($1, $2, $3::jsonb)
            """,
            session_id,
            _utcnow(),
            json.dumps(insight_json),
        )


async def get_session_list() -> list[dict[str, Any]]:
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                s.id,
                s.started_at,
                s.ended_at,
                LEFT(s.full_transcript, 240) AS transcript_preview,
                COUNT(DISTINCT tc.id) AS chunk_count,
                COUNT(DISTINCT i.id) AS insight_count
            FROM sessions s
            LEFT JOIN transcript_chunks tc ON tc.session_id = s.id
            LEFT JOIN insights i ON i.session_id = s.id
            GROUP BY s.id
            ORDER BY s.started_at DESC
            """
        )
    return [dict(row) for row in rows]


async def get_session_detail(session_id: str) -> dict[str, Any] | None:
    pool = get_pool()
    async with pool.acquire() as conn:
        session_row = await conn.fetchrow(
            """
            SELECT id, started_at, ended_at, full_transcript, diarized_transcript, session_context
            FROM sessions
            WHERE id = $1
            """,
            session_id,
        )
        if session_row is None:
            return None

        chunk_rows = await conn.fetch(
            """
            SELECT id, received_at, text
            FROM transcript_chunks
            WHERE session_id = $1
            ORDER BY id ASC
            """,
            session_id,
        )
        insight_rows = await conn.fetch(
            """
            SELECT id, generated_at, insight_json
            FROM insights
            WHERE session_id = $1
            ORDER BY id ASC
            """,
            session_id,
        )

    return {
        "session": {
            **dict(session_row),
            "diarized_transcript": _coerce_json(session_row["diarized_transcript"]),
            "session_context": _coerce_json(session_row["session_context"]),
        },
        "chunks": [dict(row) for row in chunk_rows],
        "insights": [
            {**dict(row), "insight_json": _coerce_json(row["insight_json"])}
            for row in insight_rows
        ],
    }


async def get_latest_context() -> dict[str, Any]:
    pool = get_pool()
    async with pool.acquire() as conn:
        row: Record | None = await conn.fetchrow(
            """
            SELECT context_json
            FROM app_context
            WHERE id = 1
            """
        )
    if not row:
        return _load_seed_context()
    return _coerce_json(row["context_json"])


async def replace_context(new_context: dict[str, Any]) -> dict[str, Any]:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO app_context (id, context_json, updated_at)
            VALUES (1, $1::jsonb, $2)
            ON CONFLICT (id) DO UPDATE
            SET context_json = EXCLUDED.context_json,
                updated_at = EXCLUDED.updated_at
            """,
            json.dumps(new_context),
            _utcnow(),
        )
    return new_context


async def update_context(partial_context: dict[str, Any]) -> dict[str, Any]:
    current = await get_latest_context()
    merged = _merge_context(current, partial_context)
    return await replace_context(merged)


async def update_bloc_position(country_or_bloc: str, position: str) -> dict[str, Any]:
    current = await get_latest_context()
    bloc_positions = dict(current.get("bloc_positions", {}))
    bloc_positions[country_or_bloc] = position
    current["bloc_positions"] = bloc_positions
    return await replace_context(current)
