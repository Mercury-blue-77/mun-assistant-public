from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from config import PROMPT_FILE, get_settings

logger = logging.getLogger(__name__)

try:
    from mistralai.client import Mistral
except ImportError:
    from mistralai import Mistral  # type: ignore


DEFAULT_INSIGHT = {
    "speaker_country_or_bloc": "",
    "speaker_position": "",
    "speaker_key_claim": "",
    "speaker_tone": "",
    "alignment_with_delegate": "",
    "delegate_responses": [],
    "clauses_to_cite": [],
    "pressure_points": [],
}


def _coerce_response_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        text_parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    text_parts.append(text)
        return "\n".join(text_parts)
    return str(content)


def _normalize_insight(payload: dict[str, Any]) -> dict[str, Any]:
    payload = dict(payload)
    if not payload.get("alignment_with_delegate") and payload.get("alignment_with_canada"):
        payload["alignment_with_delegate"] = payload["alignment_with_canada"]
    if "delegate_responses" not in payload and isinstance(payload.get("canada_responses"), list):
        payload["delegate_responses"] = payload["canada_responses"]

    normalized = dict(DEFAULT_INSIGHT)
    normalized.update(payload)
    normalized.pop("alignment_with_canada", None)
    normalized.pop("canada_responses", None)
    for key in (
        "speaker_country_or_bloc",
        "speaker_position",
        "speaker_key_claim",
        "speaker_tone",
        "alignment_with_delegate",
    ):
        value = normalized.get(key)
        normalized[key] = value if isinstance(value, str) else ""
    for key in ("delegate_responses", "clauses_to_cite", "pressure_points"):
        value = normalized.get(key)
        normalized[key] = value if isinstance(value, list) else []
    return normalized


async def analyze_transcript(rolling_transcript: str, session_context: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    if not settings.has_mistral_api_key or not rolling_transcript.strip():
        return dict(DEFAULT_INSIGHT)

    prompt_template = PROMPT_FILE.read_text(encoding="utf-8")
    country_position = session_context.get("country_position", "")
    system_prompt = prompt_template.format(
        session_context_json=json.dumps(session_context, indent=2, ensure_ascii=False),
        country_position=country_position
    )

    try:
        client = Mistral(api_key=settings.mistral_api_key)
        response = await asyncio.to_thread(
            client.chat.complete,
            model=settings.mistral_analysis_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": (
                        "Analyze the latest debate transcript segment and return strict JSON only.\n\n"
                        f"ROLLING_TRANSCRIPT:\n{rolling_transcript}"
                    ),
                },
            ],
            response_format={"type": "json_object"},
            temperature=0.2,
        )
        content = _coerce_response_content(response.choices[0].message.content)
        return _normalize_insight(json.loads(content))
    except Exception:
        logger.exception("Transcript analysis failed.")
        return dict(DEFAULT_INSIGHT)
