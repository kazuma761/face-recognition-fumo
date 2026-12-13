"""Runtime configuration from the environment / .env (never from code)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Config(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(REPO_ROOT / ".env"), ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    database_url: str = "postgresql+psycopg://faceattend:faceattend@127.0.0.1:5432/faceattend"
    redis_url: str = "redis://127.0.0.1:6379/0"

    jwt_secret: str = Field(default="", repr=False)
    app_encryption_key: str = Field(default="", repr=False)
    engine_media_token: str = Field(default="", repr=False)

    api_port: int = 8091
    dashboard_origin: str = "http://localhost:5173"
    cookie_secure: bool = False
    session_hours: int = 12
    data_dir: str = "./data"

    mediamtx_api: str = "http://127.0.0.1:9997"
    mediamtx_rtsp: str = "rtsp://127.0.0.1:8554"
    mediamtx_webrtc_public: str = "http://localhost:8889"

    engine_device: str = "cpu"

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir)
        if not p.is_absolute():
            p = REPO_ROOT / p
        return p

    @property
    def psycopg_dsn(self) -> str:
        """libpq DSN (for LISTEN/NOTIFY and advisory locks via plain psycopg)."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://")


@lru_cache
def get_config() -> Config:
    return Config()
