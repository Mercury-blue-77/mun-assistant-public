from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from asyncpg import Record

from config import DEFAULT_CONTEXT_FILE
from db import get_pool

DEFAULT_CONTEXT: dict[str, Any] = {
    "committee_name": "ECOSOC",
    "agenda_title": "Global Unemployment in the Context of Human Labor Replacement by AI",
    "delegate_country_name": "Canada",
    "delegate_country_code": "ca",
    "country_position": (
        "Canada supports managed technological transition with strong social safety nets, "
        "advocates for international AI governance frameworks, and emphasises reskilling "
        "and lifelong learning programs."
    ),
    "key_arguments": [],
    "bloc_positions": {},
    "preferred_tone": "Diplomatic and precise",
    "additional_context": "",
}


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _remap_legacy_context_keys(value: dict[str, Any]) -> dict[str, Any]:
    remapped = dict(value)
    if not remapped.get("country_position") and remapped.get("canada_position"):
        remapped["country_position"] = remapped["canada_position"]
    remapped.pop("canada_position", None)
    return remapped


def _load_seed_context(path: Path = DEFAULT_CONTEXT_FILE) -> dict[str, Any]:
    if not path.exists():
        return dict(DEFAULT_CONTEXT)

    loaded = json.loads(path.read_text(encoding="utf-8"))
    return _normalize_context(loaded)


def _normalize_context(value: dict[str, Any]) -> dict[str, Any]:
    context = _merge_context(DEFAULT_CONTEXT, _remap_legacy_context_keys(value))
    context.pop("canada_position", None)
    context["committee_name"] = str(
        context.get("committee_name", DEFAULT_CONTEXT["committee_name"])
    ).strip()
    context["agenda_title"] = str(
        context.get("agenda_title", DEFAULT_CONTEXT["agenda_title"])
    ).strip()
    context["delegate_country_name"] = str(
        context.get("delegate_country_name", DEFAULT_CONTEXT["delegate_country_name"])
    ).strip()
    context["delegate_country_code"] = str(
        context.get("delegate_country_code", DEFAULT_CONTEXT["delegate_country_code"])
    ).strip().lower()
    context["country_position"] = str(context.get("country_position", "")).strip()
    context["preferred_tone"] = str(context.get("preferred_tone", "")).strip()
    context["additional_context"] = str(context.get("additional_context", "")).strip()
    key_arguments = context.get("key_arguments", [])
    context["key_arguments"] = [str(item).strip() for item in key_arguments if str(item).strip()]
    bloc_positions = context.get("bloc_positions", {})
    context["bloc_positions"] = {
        str(key).strip(): str(item).strip()
        for key, item in bloc_positions.items()
        if str(key).strip() and str(item).strip()
    }
    return context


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
                user_id TEXT NOT NULL DEFAULT '',
                user_email TEXT NOT NULL DEFAULT '',
                user_role TEXT NOT NULL DEFAULT 'user',
                started_at TIMESTAMPTZ NOT NULL,
                ended_at TIMESTAMPTZ,
                full_transcript TEXT NOT NULL DEFAULT '',
                diarized_transcript JSONB NOT NULL DEFAULT '{}'::jsonb,
                processed_transcript JSONB NOT NULL DEFAULT '{}'::jsonb,
                processing_status TEXT NOT NULL DEFAULT 'live',
                processing_error TEXT NOT NULL DEFAULT '',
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
            ALTER TABLE sessions
            ADD COLUMN IF NOT EXISTS user_id TEXT NOT NULL DEFAULT '';

            ALTER TABLE sessions
            ADD COLUMN IF NOT EXISTS user_email TEXT NOT NULL DEFAULT '';

            ALTER TABLE sessions
            ADD COLUMN IF NOT EXISTS user_role TEXT NOT NULL DEFAULT 'user';

            ALTER TABLE sessions
            ADD COLUMN IF NOT EXISTS processed_transcript JSONB NOT NULL DEFAULT '{}'::jsonb;

            ALTER TABLE sessions
            ADD COLUMN IF NOT EXISTS processing_status TEXT NOT NULL DEFAULT 'live';

            ALTER TABLE sessions
            ADD COLUMN IF NOT EXISTS processing_error TEXT NOT NULL DEFAULT '';
            """
        )
        await conn.execute(
            """
            UPDATE sessions
            SET processing_status = 'processed'
            WHERE ended_at IS NOT NULL
              AND processing_status = 'live';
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


async def create_session(
    session_id: str,
    session_context: dict[str, Any],
    *,
    user_id: str,
    user_email: str,
    user_role: str,
) -> None:
    pool = get_pool()
    normalized_context = _normalize_context(session_context)
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO sessions (
                id,
                user_id,
                user_email,
                user_role,
                started_at,
                processing_status,
                session_context
            )
            VALUES ($1, $2, $3, $4, $5, 'live', $6::jsonb)
            """,
            session_id,
            user_id,
            user_email,
            user_role,
            _utcnow(),
            json.dumps(normalized_context),
        )


async def end_session(
    session_id: str,
    full_transcript: str,
    *,
    processing_status: str = "processing",
    processing_error: str = "",
) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE sessions
            SET ended_at = $2,
                full_transcript = $3,
                processing_status = $4,
                processing_error = $5
            WHERE id = $1
            """,
            session_id,
            _utcnow(),
            full_transcript,
            processing_status,
            processing_error,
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


async def save_processed_transcript(
    session_id: str,
    processed_transcript: dict[str, Any],
    *,
    processing_status: str = "processed",
    processing_error: str = "",
) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE sessions
            SET processed_transcript = $2::jsonb,
                processing_status = $3,
                processing_error = $4
            WHERE id = $1
            """,
            session_id,
            json.dumps(processed_transcript),
            processing_status,
            processing_error,
        )


async def mark_session_processing(session_id: str) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE sessions
            SET processing_status = 'processing',
                processing_error = ''
            WHERE id = $1
            """,
            session_id,
        )


async def mark_session_processing_failed(session_id: str, error_message: str) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE sessions
            SET processing_status = 'failed',
                processing_error = $2
            WHERE id = $1
            """,
            session_id,
            error_message,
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
                s.user_id,
                s.user_email,
                s.user_role,
                s.started_at,
                s.ended_at,
                LEFT(s.full_transcript, 240) AS transcript_preview,
                s.processing_status,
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
            SELECT
                id,
                user_id,
                user_email,
                user_role,
                started_at,
                ended_at,
                full_transcript,
                diarized_transcript,
                processed_transcript,
                processing_status,
                processing_error,
                session_context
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
            "processed_transcript": _coerce_json(session_row["processed_transcript"]),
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
    return _normalize_context(_coerce_json(row["context_json"]))


async def replace_context(new_context: dict[str, Any]) -> dict[str, Any]:
    pool = get_pool()
    normalized_context = _normalize_context(new_context)
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO app_context (id, context_json, updated_at)
            VALUES (1, $1::jsonb, $2)
            ON CONFLICT (id) DO UPDATE
            SET context_json = EXCLUDED.context_json,
                updated_at = EXCLUDED.updated_at
            """,
            json.dumps(normalized_context),
            _utcnow(),
        )
    return normalized_context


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
