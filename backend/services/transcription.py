from __future__ import annotations

import asyncio
import io
import logging
import wave
from pathlib import Path
from typing import Any

from config import get_settings

logger = logging.getLogger(__name__)

try:
    from mistralai.client import Mistral
except ImportError:
    from mistralai import Mistral  # type: ignore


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
            response = await asyncio.to_thread(
                client.audio.transcriptions.complete,
                model=settings.mistral_offline_model,
                file={"content": handle, "file_name": wav_file.name},
                diarize=True,
                timestamp_granularities=["segment"],
                timeout_ms=300000,
            )
        return _normalize_sdk_payload(response)
    except Exception:
        logger.exception("Failed to finalize diarized transcript for session %s", session_id)
        return {}
