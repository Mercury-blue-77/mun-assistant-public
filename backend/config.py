from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent if (BACKEND_DIR.parent / "frontend").exists() else BACKEND_DIR
PROMPT_FILE = BACKEND_DIR / "prompts" / "analysis_system.txt"
DEFAULT_CONTEXT_FILE = BACKEND_DIR / "session_context.json"

load_dotenv(PROJECT_ROOT / ".env")


def _split_csv(value: str) -> list[str]:
    if not value.strip():
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


@dataclass(slots=True)
class Settings:
    mistral_api_key: str
    mistral_realtime_model: str
    mistral_realtime_target_delay_ms: int
    mistral_realtime_flush_ms: int
    mistral_offline_model: str
    mistral_analysis_model: str
    analysis_interval_seconds: int
    chunk_duration_ms: int
    max_rolling_transcript_words: int
    backend_host: str
    backend_port: int
    postgres_db: str
    postgres_user: str
    postgres_password: str
    postgres_host: str
    postgres_port: int
    cors_origins: list[str]
    traefik_domain: str
    admin_api_key: str
    session_audio_dir: Path
    auth_jwks_url: str
    auth_jwt_issuer: str
    auth_jwt_audience: str

    @property
    def postgres_dsn(self) -> str:
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def has_mistral_api_key(self) -> bool:
        return bool(self.mistral_api_key.strip())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    audio_dir = Path(os.getenv("SESSION_AUDIO_DIR", str(BACKEND_DIR / "storage" / "audio")))
    audio_dir.mkdir(parents=True, exist_ok=True)

    cors_value = os.getenv("CORS_ORIGINS", "*")
    cors_origins = ["*"] if cors_value.strip() == "*" else _split_csv(cors_value)

    return Settings(
        mistral_api_key=os.getenv("MISTRAL_API_KEY", ""),
        mistral_realtime_model=os.getenv(
            "MISTRAL_VOXTRAL_REALTIME_MODEL",
            "voxtral-mini-transcribe-realtime-2602",
        ),
        mistral_realtime_target_delay_ms=int(
            os.getenv("MISTRAL_REALTIME_TARGET_DELAY_MS", "1200")
        ),
        mistral_realtime_flush_ms=int(
            os.getenv("MISTRAL_REALTIME_FLUSH_MS", "3200")
        ),
        mistral_offline_model=os.getenv(
            "MISTRAL_VOXTRAL_OFFLINE_MODEL",
            "voxtral-mini-latest",
        ),
        mistral_analysis_model=os.getenv(
            "MISTRAL_ANALYSIS_MODEL",
            "mistral-large-latest",
        ),
        analysis_interval_seconds=int(os.getenv("ANALYSIS_INTERVAL_SECONDS", "12")),
        chunk_duration_ms=int(os.getenv("CHUNK_DURATION_MS", "400")),
        max_rolling_transcript_words=int(os.getenv("MAX_ROLLING_TRANSCRIPT_WORDS", "400")),
        backend_host=os.getenv("BACKEND_HOST", "0.0.0.0"),
        backend_port=int(os.getenv("BACKEND_PORT", "8000")),
        postgres_db=os.getenv("POSTGRES_DB", "mun_assistant"),
        postgres_user=os.getenv("POSTGRES_USER", "mun_assistant"),
        postgres_password=os.getenv("POSTGRES_PASSWORD", "mun_assistant_password"),
        postgres_host=os.getenv("POSTGRES_HOST", "postgres"),
        postgres_port=int(os.getenv("POSTGRES_PORT", "5432")),
        cors_origins=cors_origins,
        traefik_domain=os.getenv("TRAEFIK_DOMAIN", "mun.localhost"),
        admin_api_key=os.getenv("ADMIN_API_KEY", "").strip(),
        session_audio_dir=audio_dir,
        auth_jwks_url=os.getenv("AUTH_JWKS_URL", "http://127.0.0.1:3001/auth/jwks").strip(),
        auth_jwt_issuer=os.getenv("AUTH_JWT_ISSUER", "http://127.0.0.1:3001").strip(),
        auth_jwt_audience=os.getenv("AUTH_JWT_AUDIENCE", "mun-assistant-api").strip(),
    )
