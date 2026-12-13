"""Settings keys: one Pydantic schema per key, with defaults seeded by the first migration.

Recognition, pipeline (fps/motion) and retention settings apply live (engine LISTENs on
settings_changed). Device and recogniser-model changes need an engine restart.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator


class Recognition(BaseModel):
    accept_single: float = Field(0.60, ge=0, le=1)
    accept_mean: float = Field(0.45, ge=0, le=1)
    min_margin: float = Field(0.05, ge=0, le=1)
    min_face_px: int = Field(60, ge=16, le=1000)
    min_det_score: float = Field(0.6, ge=0, le=1)
    max_yaw: float = Field(0.35, ge=0, le=1)
    min_blur: float = Field(40, ge=0)
    embeds_identified: int = Field(3, ge=1, le=16)     # CPU profile cap when identified
    embeds_unknown: int = Field(5, ge=1, le=16)        # CPU profile cap before "unknown"
    gpu_embeds_max: int = Field(8, ge=1, le=32)        # GPU profile: up to 8, stop once identified
    dedupe_s: int = Field(300, ge=0)
    auto_enrich: bool = False
    models_to_store: list[str] = ["w600k_r50", "w600k_mbf"]
    # Enrollment checks (Section 5)
    enroll_min_face_px: int = 112
    enroll_min_det_score: float = 0.7
    enroll_max_yaw: float = 0.25
    enroll_min_blur: float = 60
    same_person_min: float = 0.35
    duplicate_warn: float = 0.55
    unknown_cluster_min: float = 0.5

    @field_validator("models_to_store")
    @classmethod
    def _known_models(cls, v: list[str]) -> list[str]:
        from facecore.models import RECOGNIZERS

        bad = [m for m in v if m not in RECOGNIZERS]
        if bad or not v:
            raise ValueError(f"models_to_store must be a non-empty subset of {RECOGNIZERS}")
        return v


class Pipeline(BaseModel):
    # None = use the profile file's value (engine/profiles/<device>.yaml)
    fps_idle: float | None = Field(None, gt=0, le=30)
    fps_active: float | None = Field(None, gt=0, le=30)
    motion_threshold: int = Field(25, ge=1, le=255)
    motion_min_pct: float = Field(0.4, ge=0.01, le=50)   # % of ROI pixels changed
    motion_hold_s: float = Field(2.0, ge=0, le=30)


class Site(BaseModel):
    timezone: str = "Asia/Kolkata"

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        from zoneinfo import ZoneInfo

        ZoneInfo(v)
        return v


class Notifications(BaseModel):
    enabled: bool = False                    # master switch: off until an admin turns it on
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password_enc: str | None = None     # Fernet token (base64 text); never returned in full
    smtp_starttls: bool = True
    sender: str = ""
    recipients_by_department: dict[str, list[str]] = {}
    webhook_url_enc: str | None = None
    webhook_secret_enc: str | None = None
    rule_unknown_cameras: list[int] = []
    rule_employee_late: bool = False


class Retention(BaseModel):
    events_days: int = Field(90, ge=1)
    snapshots_days: int = Field(30, ge=1)
    unknown_days: int = Field(30, ge=1)
    live_crops_days: int = Field(1, ge=1)
    run_at: str = "02:00"


SCHEMAS: dict[str, type[BaseModel]] = {
    "recognition": Recognition,
    "pipeline": Pipeline,
    "site": Site,
    "notifications": Notifications,
    "retention": Retention,
}

LIVE_KEYS = {"recognition", "pipeline", "retention", "site", "notifications"}
RESTART_NOTE = "Device and recogniser model changes need an engine restart."


def defaults() -> dict[str, dict[str, Any]]:
    return {k: m().model_dump() for k, m in SCHEMAS.items()}


def validate(key: str, value: dict[str, Any]) -> dict[str, Any]:
    if key not in SCHEMAS:
        raise KeyError(key)
    return SCHEMAS[key].model_validate(value).model_dump()


def load(key: str, raw: dict[str, Any] | None) -> BaseModel:
    """Parse a stored value, filling any new fields with defaults."""
    model = SCHEMAS[key]
    base = model().model_dump()
    base.update(raw or {})
    return model.model_validate(base)
