"""Application settings. `.env` is resolved from the project root, never from CWD."""
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_DIR = PROJECT_ROOT / "frontend"
UPLOAD_DIR = PROJECT_ROOT / "backend" / "uploads"
# chat photos are private: NOT under /uploads (public static), served only to participants
CHAT_UPLOAD_DIR = PROJECT_ROOT / "backend" / "chat_uploads"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    DEBUG: bool = False
    PUBLIC_URL: str = "http://localhost:8000"
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:8000"])

    JWT_SECRET: str = "change-me"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 120
    COOKIE_NAME: str = "obramap_session"
    COOKIE_SECURE: bool = False

    DATABASE_URL: str = "postgresql+asyncpg://obramap:obramap@localhost:5432/obramap"
    TEST_DATABASE_URL: str = "postgresql+asyncpg://obramap:obramap@localhost:5432/obramap_test"

    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""

    STRIPE_SECRET_KEY: str = ""
    STRIPE_PUBLISHABLE_KEY: str = ""
    STRIPE_WEBHOOK_SECRET: str = ""
    STRIPE_CONNECT_WEBHOOK_SECRET: str = ""  # only if Connect events use a separate endpoint
    PLATFORM_FEE_PERCENT: int = Field(default=10, ge=0, le=50)
    CURRENCY: str = "eur"

    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = "ObraMap <no-reply@obramap.local>"  # Gmail: must be the SMTP_USER address
    SMTP_REPLY_TO: str = ""
    SMTP_RETRIES: int = 3
    SMTP_RETRY_PAUSE_S: float = 5

    NOMINATIM_URL: str = "https://nominatim.openstreetmap.org"
    NOMINATIM_USER_AGENT: str = "ObraMap/2.0 (dev)"

    LOGIN_MAX_FAILS: int = 5
    LOGIN_LOCK_MINUTES: int = 15
    JOB_EXPIRE_DAYS: int = 30

    # messenger
    REMIND_QUOTE_HOURS: int = 48       # pending proposal → reminder to the client
    REMIND_CONFIRM_HOURS: int = 72     # work marked done but not confirmed → reminder
    REMINDER_EVERY_S: int = 600
    RUN_REMINDERS: bool = True  # false in the web container: a separate worker runs the loop
    RESPONSE_STATS_MIN_THREADS: int = 1  # chats needed before "suele responder en…" is shown

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str):
            v = [o.strip() for o in v.split(",") if o.strip()]
        if "*" in v:
            raise ValueError("CORS_ORIGINS must list explicit origins, '*' is not allowed")
        return v

    @model_validator(mode="after")
    def _strong_secret(self):
        if not self.DEBUG and (len(self.JWT_SECRET) < 32 or self.JWT_SECRET == "change-me"):
            raise ValueError("JWT_SECRET must be at least 32 chars outside DEBUG")
        return self

    @property
    def public_origin(self) -> str:
        return self.PUBLIC_URL.rstrip("/")

    @property
    def stripe_enabled(self) -> bool:
        return self.STRIPE_SECRET_KEY.startswith("sk_test_")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
