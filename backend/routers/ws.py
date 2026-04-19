from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from websockets.exceptions import ConnectionClosedError

from auth import AuthUser, authenticate_bearer_token
from config import get_settings
from services.analysis import analyze_transcript
from services.session_store import (
    create_session,
    end_session,
    get_latest_context,
    mark_session_processing,
    mark_session_processing_failed,
    save_chunk,
    save_diarized_transcript,
    save_insight,
    save_processed_transcript,
    update_context,
)
from services.transcription import (
    build_processed_transcript,
    extract_realtime_segment_text,
    finalize_diarized_transcript,
    open_realtime_transcription_connection,
    prepare_realtime_audio_chunk,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/ws", tags=["ws"])


@dataclass(slots=True)
class LiveSessionState:
    session_id: str
    user: AuthUser
    session_context: dict[str, Any]
    audio_format: str = "webm_opus"
    sample_rate: int = 16000
    channels: int = 1
    transcript_parts: list[str] = field(default_factory=list)
    rolling_words: deque[str] = field(default_factory=deque)
    last_analyzed_text: str = ""
    chunk_count: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def append_transcript(self, text: str, max_words: int) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        async with self.lock:
            self.transcript_parts.append(cleaned)
            self.chunk_count += 1
            for word in cleaned.split():
                self.rolling_words.append(word)
            while len(self.rolling_words) > max_words:
                self.rolling_words.popleft()

    async def get_full_transcript(self) -> str:
        async with self.lock:
            return " ".join(self.transcript_parts).strip()

    async def get_rolling_transcript(self) -> str:
        async with self.lock:
            return " ".join(self.rolling_words).strip()

    async def update_context(self, new_context: dict[str, Any]) -> None:
        async with self.lock:
            self.session_context = new_context

    async def update_audio_config(self, audio_format: str, sample_rate: int, channels: int) -> None:
        async with self.lock:
            self.audio_format = audio_format
            self.sample_rate = sample_rate
            self.channels = channels

    async def get_audio_config(self) -> tuple[str, int, int]:
        async with self.lock:
            return self.audio_format, self.sample_rate, self.channels


async def _send_json_safe(
    websocket: WebSocket,
    state: LiveSessionState,
    payload: dict[str, Any],
) -> None:
    try:
        async with state.send_lock:
            await websocket.send_json(payload)
    except RuntimeError:
        logger.debug("WebSocket already closed while sending payload.")
    except Exception:
        logger.exception("Failed to send websocket payload.")


async def _drain_audio_queue(audio_queue: asyncio.Queue[bytes | None]) -> None:
    while True:
        chunk = await audio_queue.get()
        audio_queue.task_done()
        if chunk is None:
            return


async def _transcription_worker(
    websocket: WebSocket,
    state: LiveSessionState,
    audio_queue: asyncio.Queue[bytes | None],
) -> None:
    settings = get_settings()
    first_chunk = await audio_queue.get()
    if first_chunk is None:
        audio_queue.task_done()
        return
    if not settings.has_mistral_api_key:
        logger.warning(
            "Skipping realtime transcription for session %s because no Mistral API key "
            "is configured.",
            state.session_id,
        )
        audio_queue.task_done()
        await _drain_audio_queue(audio_queue)
        return

    audio_format, sample_rate, channels = await state.get_audio_config()
    flush_threshold_bytes = max(
        sample_rate
        * 2
        * max(settings.mistral_realtime_flush_ms, settings.chunk_duration_ms)
        // 1000,
        1,
    )
    try:
        async with await open_realtime_transcription_connection(
            sample_rate=sample_rate
        ) as connection:
            async def sender() -> None:
                chunk: bytes | None = first_chunk
                pending_flush_bytes = 0
                while True:
                    try:
                        if chunk is None:
                            if pending_flush_bytes:
                                await connection.flush_audio()
                            await connection.end_audio()
                            return

                        pcm_chunk = await prepare_realtime_audio_chunk(
                            chunk,
                            state.session_id,
                            input_format=audio_format,
                            sample_rate=sample_rate,
                            channels=channels,
                        )
                        if pcm_chunk:
                            await connection.send_audio(pcm_chunk)
                            pending_flush_bytes += len(pcm_chunk)
                            if pending_flush_bytes >= flush_threshold_bytes:
                                await connection.flush_audio()
                                pending_flush_bytes = 0
                    finally:
                        audio_queue.task_done()
                    chunk = await audio_queue.get()

            sender_task = asyncio.create_task(sender())
            try:
                async for event in connection:
                    if getattr(event, "type", None) == "error":
                        logger.warning(
                            "Realtime transcription stream returned an error event for session %s",
                            state.session_id,
                        )
                        break

                    transcript_text = extract_realtime_segment_text(event)
                    if not transcript_text:
                        continue

                    await state.append_transcript(
                        transcript_text,
                        settings.max_rolling_transcript_words,
                    )
                    await save_chunk(state.session_id, transcript_text)
                    await _send_json_safe(
                        websocket,
                        state,
                        {
                            "type": "transcript",
                            "text": transcript_text,
                            "sequence": state.chunk_count,
                        },
                    )
            finally:
                await sender_task
    except ConnectionClosedError:
        logger.warning(
            "Realtime transcription stream closed early for session %s",
            state.session_id,
        )
    except Exception:
        logger.exception("Realtime transcription worker failed for session %s", state.session_id)
        await _send_json_safe(
            websocket,
            state,
            {"type": "error", "message": "Audio transcription failed."},
        )
        await _drain_audio_queue(audio_queue)


async def _analysis_worker(
    websocket: WebSocket,
    state: LiveSessionState,
    stop_event: asyncio.Event,
) -> None:
    settings = get_settings()
    while not stop_event.is_set():
        await asyncio.sleep(settings.analysis_interval_seconds)
        rolling_transcript = await state.get_rolling_transcript()
        if not rolling_transcript or rolling_transcript == state.last_analyzed_text:
            continue

        try:
            insight = await analyze_transcript(rolling_transcript, state.session_context)
            state.last_analyzed_text = rolling_transcript
            if any(insight.values()):
                await save_insight(state.session_id, insight)
                await _send_json_safe(websocket, state, {"type": "insight", **insight})
        except Exception:
            logger.exception("Analysis worker failed for session %s", state.session_id)
            await _send_json_safe(
                websocket,
                state,
                {"type": "error", "message": "Transcript analysis failed."},
            )


async def _process_session_transcript(
    websocket: WebSocket,
    state: LiveSessionState,
    *,
    notify_client: bool,
) -> None:
    full_transcript = await state.get_full_transcript()
    await mark_session_processing(state.session_id)
    if notify_client:
        await _send_json_safe(
            websocket,
            state,
            {
                "type": "processing",
                "status": "processing",
                "message": "Generating labeled transcript in the background.",
            },
        )

    diarized_payload: dict[str, Any] = {}
    processing_error = ""

    try:
        diarized_payload = await finalize_diarized_transcript(state.session_id)
        if diarized_payload:
            await save_diarized_transcript(state.session_id, diarized_payload)
    except Exception as exc:
        processing_error = str(exc)
        logger.exception("Processed transcript generation failed for session %s", state.session_id)

    processed_transcript = build_processed_transcript(full_transcript, diarized_payload)
    has_labels = processed_transcript.get("mode") == "processed"
    processing_status = "processed" if has_labels else "fallback"

    if processing_error:
        await mark_session_processing_failed(state.session_id, processing_error)

    await save_processed_transcript(
        state.session_id,
        processed_transcript,
        processing_status=processing_status,
        processing_error="" if has_labels else processing_error,
    )

    if notify_client:
        await _send_json_safe(
            websocket,
            state,
            {
                "type": "processed_transcript",
                "session_id": state.session_id,
                "processing_status": processing_status,
                "processed_transcript": processed_transcript,
            },
        )
        await _send_json_safe(
            websocket,
            state,
            {
                "type": "processing",
                "status": processing_status,
                "message": (
                    "Processed transcript is ready."
                    if has_labels
                    else "Raw transcript was kept because labels are not ready."
                ),
            },
        )


async def _close_with_error(websocket: WebSocket, message: str, code: int = 4401) -> None:
    try:
        await websocket.send_json({"type": "error", "message": message})
    finally:
        await websocket.close(code=code)


async def _authenticate_websocket(websocket: WebSocket) -> AuthUser | None:
    try:
        message = await asyncio.wait_for(websocket.receive(), timeout=10)
    except TimeoutError:
        await _close_with_error(websocket, "Authentication timed out.")
        return None

    if message["type"] == "websocket.disconnect":
        return None

    text_data = message.get("text")
    if not text_data:
        await _close_with_error(websocket, "Authentication payload is required.")
        return None

    try:
        payload = json.loads(text_data)
    except json.JSONDecodeError:
        await _close_with_error(websocket, "Authentication payload must be valid JSON.")
        return None

    if payload.get("type") != "auth":
        await _close_with_error(websocket, "Authentication is required before using the socket.")
        return None

    token = str(payload.get("token", "")).strip()
    if not token:
        await _close_with_error(websocket, "Bearer token is required.")
        return None

    try:
        user = await authenticate_bearer_token(token)
    except HTTPException:
        await _close_with_error(websocket, "Invalid or expired bearer token.")
        return None

    return user


@router.websocket("/stream")
async def websocket_stream(websocket: WebSocket) -> None:
    await websocket.accept()

    user = await _authenticate_websocket(websocket)
    if user is None:
        return

    settings = get_settings()
    session_id = uuid4().hex
    session_context = await get_latest_context()
    state = LiveSessionState(session_id=session_id, user=user, session_context=session_context)
    audio_queue: asyncio.Queue[bytes | None] = asyncio.Queue()
    stop_event = asyncio.Event()
    client_disconnected = False

    await create_session(
        session_id,
        session_context,
        user_id=user.id,
        user_email=user.email,
        user_role=user.primary_role,
    )
    await _send_json_safe(
        websocket,
        state,
        {
            "type": "session_started",
            "session_id": session_id,
            "chunk_duration_ms": settings.chunk_duration_ms,
            "session_context": session_context,
            "user": {
                "id": user.id,
                "email": user.email,
                "role": user.primary_role,
            },
        },
    )

    transcription_task = asyncio.create_task(_transcription_worker(websocket, state, audio_queue))
    analysis_task = asyncio.create_task(_analysis_worker(websocket, state, stop_event))

    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                client_disconnected = True
                break

            if message.get("bytes") is not None:
                await audio_queue.put(message["bytes"])
                continue

            text_data = message.get("text")
            if not text_data:
                continue

            try:
                payload = json.loads(text_data)
            except json.JSONDecodeError:
                await _send_json_safe(
                    websocket,
                    state,
                    {"type": "error", "message": "Invalid JSON control message."},
                )
                continue

            message_type = payload.get("type")
            if message_type == "context_update":
                if not state.user.is_admin:
                    await _send_json_safe(
                        websocket,
                        state,
                        {"type": "error", "message": "Admin role required to update context."},
                    )
                    continue
                updated = await update_context(payload.get("data", {}))
                await state.update_context(updated)
                await _send_json_safe(websocket, state, {"type": "context", "data": updated})
            elif message_type == "audio_config":
                data = payload.get("data", {})
                audio_format = str(data.get("format", "webm_opus"))
                sample_rate = int(data.get("sample_rate", 16000))
                channels = int(data.get("channels", 1))
                await state.update_audio_config(audio_format, sample_rate, channels)
            elif message_type == "stop":
                break
    except WebSocketDisconnect:
        client_disconnected = True
        logger.info("Client disconnected from session %s", session_id)
    finally:
        stop_event.set()
        await audio_queue.put(None)
        await audio_queue.join()
        await transcription_task
        analysis_task.cancel()
        try:
            await analysis_task
        except asyncio.CancelledError:
            pass

        full_transcript = await state.get_full_transcript()
        await end_session(session_id, full_transcript, processing_status="processing")

        if full_transcript:
            await _process_session_transcript(
                websocket,
                state,
                notify_client=not client_disconnected,
            )
        else:
            await save_processed_transcript(
                session_id,
                {"mode": "raw_fallback", "source": "live_transcript", "segments": []},
                processing_status="processed",
            )

        try:
            await websocket.close()
        except Exception:
            pass
