from __future__ import annotations

import asyncio
import io
import logging
import re
import wave
from pathlib import Path
from typing import Any

from config import get_settings

logger = logging.getLogger(__name__)

try:
    from mistralai.client import Mistral
except ImportError:
    from mistralai import Mistral  # type: ignore

from mistralai.client.models import AudioFormat


def _pcm_path(session_id: str) -> Path:
    return get_settings().session_audio_dir / f"{session_id}.pcm"


def _wav_path(session_id: str) -> Path:
    return get_settings().session_audio_dir / f"{session_id}.wav"


async def _append_pcm_audio(session_id: str, pcm_chunk: bytes) -> None:
    if not pcm_chunk:
        return

    path = _pcm_path(session_id)
    await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
    await asyncio.to_thread(_append_bytes_sync, path, pcm_chunk)


def _append_bytes_sync(path: Path, data: bytes) -> None:
    with path.open("ab") as handle:
        handle.write(data)


async def _transcode_webm_to_pcm(chunk: bytes) -> bytes:
    if not chunk:
        return b""

    try:
        process = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "webm",
            "-i",
            "pipe:0",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        logger.warning("ffmpeg is not installed or not available in PATH.")
        return b""

    stdout, stderr = await process.communicate(chunk)

    if process.returncode != 0:
        message = stderr.decode("utf-8", errors="ignore").strip()
        logger.warning("ffmpeg transcoding failed: %s", message or "unknown error")
        return b""

    return stdout


def _clean_live_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _normalize_sdk_payload(payload: Any) -> dict[str, Any]:
    if payload is None:
        return {}
    if hasattr(payload, "model_dump"):
        return payload.model_dump()
    if hasattr(payload, "dict"):
        return payload.dict()
    if isinstance(payload, dict):
        return payload
    return {"value": str(payload)}


def _extract_text(payload: Any) -> str:
    normalized = _normalize_sdk_payload(payload)
    text = normalized.get("text", "")
    return text.strip() if isinstance(text, str) else ""


def _pcm_to_wav_bytes(raw_pcm: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(raw_pcm)
    return buffer.getvalue()


def _coerce_timestamp_ms(value: Any) -> int | None:
    if isinstance(value, (int, float)):
        if value > 10_000:
            return int(value)
        return int(float(value) * 1000)
    return None


def _normalize_speaker_label(value: Any) -> str:
    if isinstance(value, int):
        return f"Speaker {value + 1}"
    if isinstance(value, str):
        cleaned = value.replace("_", " ").strip()
        if not cleaned:
            return "Speaker"
        if cleaned.lower().startswith("speaker "):
            return cleaned.title()
        return cleaned
    return "Speaker"


def _extract_diarized_segments(payload: dict[str, Any]) -> list[dict[str, Any]]:
    raw_segments = payload.get("segments")
    if not isinstance(raw_segments, list):
        return []

    segments: list[dict[str, Any]] = []
    for item in raw_segments:
        if not isinstance(item, dict):
            continue

        text = str(item.get("text", "")).strip()
        if not text:
            continue

        speaker_value = item.get("speaker")
        segment = {
            "speaker_label": _normalize_speaker_label(speaker_value),
            "speaker_key": str(speaker_value).strip() if speaker_value is not None else "",
            "text": text,
            "start_ms": (
                _coerce_timestamp_ms(item.get("start"))
                or _coerce_timestamp_ms(item.get("start_time"))
                or _coerce_timestamp_ms(item.get("start_ms"))
            ),
            "end_ms": (
                _coerce_timestamp_ms(item.get("end"))
                or _coerce_timestamp_ms(item.get("end_time"))
                or _coerce_timestamp_ms(item.get("end_ms"))
            ),
        }
        segments.append(segment)

    return segments


def build_processed_transcript(
    raw_transcript: str,
    diarized_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    diarized = diarized_payload or {}
    diarized_segments = _extract_diarized_segments(diarized)
    if diarized_segments:
        return {
            "mode": "processed",
            "source": "diarized",
            "segments": diarized_segments,
        }

    fallback_segments = []
    parts = [item.strip() for item in re.split(r"(?<=[.!?])\s+", raw_transcript) if item.strip()]
    if not parts and raw_transcript.strip():
        parts = [raw_transcript.strip()]

    for part in parts:
        fallback_segments.append(
            {
                "speaker_label": "Awaiting labels",
                "speaker_key": "",
                "text": part,
                "start_ms": None,
                "end_ms": None,
            }
        )

    return {
        "mode": "raw_fallback",
        "source": "live_transcript",
        "segments": fallback_segments,
    }


async def stream_audio_chunk(
    chunk: bytes,
    session_id: str,
    *,
    input_format: str = "webm_opus",
    sample_rate: int = 16000,
    channels: int = 1,
) -> str:
    settings = get_settings()
    if not settings.has_mistral_api_key:
        return ""

    if input_format == "pcm_s16le":
        if channels != 1 or sample_rate != 16000:
            logger.warning(
                "Unsupported PCM audio format for session %s: sample_rate=%s channels=%s",
                session_id,
                sample_rate,
                channels,
            )
            return ""
        pcm_chunk = chunk
    else:
        pcm_chunk = await _transcode_webm_to_pcm(chunk)

    await _append_pcm_audio(session_id, pcm_chunk)
    if not pcm_chunk:
        return ""

    try:
        client = Mistral(api_key=settings.mistral_api_key)
        wav_bytes = _pcm_to_wav_bytes(pcm_chunk, sample_rate=sample_rate, channels=channels)
        response = await asyncio.to_thread(
            client.audio.transcriptions.complete,
            model=settings.mistral_offline_model,
            file={"content": wav_bytes, "file_name": f"{session_id}.wav"},
            diarize=False,
            timestamp_granularities=["segment"],
            timeout_ms=120000,
        )
        return _extract_text(response)
    except Exception:
        logger.exception("Failed to transcribe chunk for session %s", session_id)
        return ""


async def prepare_realtime_audio_chunk(
    chunk: bytes,
    session_id: str,
    *,
    input_format: str = "pcm_s16le",
    sample_rate: int = 16000,
    channels: int = 1,
) -> bytes:
    if input_format == "pcm_s16le":
        if channels != 1 or sample_rate != 16000:
            logger.warning(
                "Unsupported PCM audio format for realtime session %s: sample_rate=%s channels=%s",
                session_id,
                sample_rate,
                channels,
            )
            return b""
        pcm_chunk = chunk
    else:
        pcm_chunk = await _transcode_webm_to_pcm(chunk)

    await _append_pcm_audio(session_id, pcm_chunk)
    return pcm_chunk


async def stream_realtime_transcription(
    audio_stream: Any,
    *,
    sample_rate: int = 16000,
) -> Any:
    settings = get_settings()
    if not settings.has_mistral_api_key:
        return

    client = Mistral(api_key=settings.mistral_api_key)
    async for event in client.audio.realtime.transcribe_stream(
        audio_stream,
        model=settings.mistral_realtime_model,
        audio_format=AudioFormat(
            encoding="pcm_s16le",
            sample_rate=sample_rate,
        ),
        target_streaming_delay_ms=settings.mistral_realtime_target_delay_ms,
        timeout_ms=120000,
    ):
        yield event


async def open_realtime_transcription_connection(
    *,
    sample_rate: int = 16000,
) -> Any:
    settings = get_settings()
    client = Mistral(api_key=settings.mistral_api_key)
    return await client.audio.realtime.connect(
        model=settings.mistral_realtime_model,
        audio_format=AudioFormat(
            encoding="pcm_s16le",
            sample_rate=sample_rate,
        ),
        target_streaming_delay_ms=settings.mistral_realtime_target_delay_ms,
        timeout_ms=120000,
    )


def extract_realtime_segment_text(event: Any) -> str:
    event_type = getattr(event, "type", None)
    if event_type == "transcription.segment":
        return _clean_live_text(getattr(event, "text", ""))
    if event_type == "transcription.done":
        return _clean_live_text(getattr(event, "text", ""))
    return ""


def _write_wave_file_sync(raw_pcm: bytes, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(destination), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(16000)
        wav_file.writeframes(raw_pcm)


async def _ensure_wave_file(session_id: str) -> Path | None:
    pcm_file = _pcm_path(session_id)
    if not pcm_file.exists():
        return None

    raw_pcm = await asyncio.to_thread(pcm_file.read_bytes)
    if not raw_pcm:
        return None

    wav_file = _wav_path(session_id)
    await asyncio.to_thread(_write_wave_file_sync, raw_pcm, wav_file)
    return wav_file


async def finalize_diarized_transcript(session_id: str) -> dict[str, Any]:
    settings = get_settings()
    if not settings.has_mistral_api_key:
        return {}

    wav_file = await _ensure_wave_file(session_id)
    if wav_file is None:
        return {}

    try:
        client = Mistral(api_key=settings.mistral_api_key)
        with wav_file.open("rb") as handle:
            wav_bytes = handle.read()
            response = await asyncio.to_thread(
                client.audio.transcriptions.complete,
                model=settings.mistral_offline_model,
                file={"content": wav_bytes, "file_name": wav_file.name},
                diarize=True,
                timestamp_granularities=["segment"],
                timeout_ms=300000,
            )
        return _normalize_sdk_payload(response)
    except Exception:
        logger.exception("Failed to finalize diarized transcript for session %s", session_id)
        return {}
