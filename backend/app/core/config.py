"""Application settings. `.env` is resolved from the project root, never from CWD."""
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_DIR = PROJECT_ROOT / "frontend"
UPLOAD_DIR = PROJECT_ROOT / "backend" / "uploads"
# chat photos are private: NOT under /uploads (public static), served only to participants
CHAT_UPLOAD_DIR = PROJECT_ROOT / "backend" / "chat_uploads"
# job photos are served via API so banned users' photos are hidden immediately
JOB_UPLOAD_DIR = PROJECT_ROOT / "backend" / "job_uploads"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    DEBUG: bool = False
    PUBLIC_URL: str = "http://localhost:8000"
    # site owner on the legal pages (aviso legal, privacidad): the HTML has %OWNER_NAME% / %CONTACT_EMAIL%,
    # filled in by main.py when the page is served. Change it here only.
    OWNER_NAME: str = "Oleksandr Naidukh"
    CONTACT_EMAIL: str = "info@obramap.eu"
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:8000"])

    JWT_SECRET: str = "change-me"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 120  # session without «Recordarme»
    REMEMBER_DAYS: int = 30        # «Recordarme»
    COOKIE_NAME: str = "obramap_session"
    COOKIE_SECURE: bool = False

    DATABASE_URL: str = "postgresql+asyncpg://obramap:obramap@localhost:5432/obramap"
    TEST_DATABASE_URL: str = "postgresql+asyncpg://obramap:obramap@localhost:5432/obramap_test"

    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""

    # who may open admin.html (reports & sanctions); comma-separated, compared lowercase
    ADMIN_EMAILS: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # mail: "brevo" (HTTPS API, production) or "smtp" (Gmail, local dev)
    EMAIL_PROVIDER: Literal["smtp", "brevo"] = "smtp"
    BREVO_API_KEY: str = ""
    EMAIL_TIMEOUT_S: float = 15
    EMAIL_RETRIES: int = 3
    EMAIL_RETRY_PAUSE_S: float = 5
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    # sender for both providers. Gmail SMTP: the SMTP_USER address; Brevo: a verified sender in Brevo
    SMTP_FROM: str = "ObraMap <no-reply@obramap.local>"
    SMTP_REPLY_TO: str = ""

    NOMINATIM_URL: str = "https://nominatim.openstreetmap.org"
    NOMINATIM_USER_AGENT: str = "ObraMap/2.0 (dev)"

    # privacy: bump a version → the cookie banner (frontend/js/consent.js POLICY_VERSION) / terms consent again
    COOKIE_POLICY_VERSION: str = "2026-11-29"
    TERMS_VERSION: str = "2026-12-05"  # 18+ and Términos + Privacidad accepted at sign-up
    CONSENT_LOG_RETENTION_DAYS: int = 3 * 365
    # moderation: warnings and reports older than this are deleted by the worker (the ban itself stays)
    MODERATION_RETENTION_DAYS: int = 2 * 365
    # HMAC key for the e-mail hash kept from banned accounts (blocks signing up again). Own secret, not
    # JWT_SECRET: rotating the JWT key must not silently lift every ban. Required (≥32 chars) outside DEBUG.
    BAN_HASH_SECRET: str = ""

    # true → Content-Security-Policy-Report-Only (violations only reported to /api/csp-report)
    CSP_REPORT_ONLY: bool = False

    # reverse proxies whose X-Forwarded-For is believed (comma-separated IPs / CIDR). Empty (local dev) → the
    # header is ignored and the TCP peer is the client. Production: the compose network (only Caddy talks to api)
    TRUSTED_PROXIES: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # email confirmation links («Confirma tu email», «Cambiar email») and password reset
    EMAIL_TOKEN_HOURS: int = 24
    PASSWORD_RESET_HOURS: int = 1
    EMAIL_RESEND_GAP_S: int = 120   # «Reenviar»: at most one link every 2 minutes…
    EMAIL_RESEND_PER_DAY: int = 5   # …and 5 links a day per account (the sign-up mail counts)

    LOGIN_MAX_FAILS: int = 5
    LOGIN_LOCK_MINUTES: int = 15
    JOB_EXPIRE_DAYS: int = 30
    MAX_JOB_PHOTOS: int = 5
    MAX_USER_JOB_PHOTOS: int = 50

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

    @field_validator("ADMIN_EMAILS", mode="before")
    @classmethod
    def _split_admins(cls, v):
        if isinstance(v, str):
            v = v.split(",")
        return [e.strip().lower() for e in v if e.strip()]

    @field_validator("TRUSTED_PROXIES", mode="before")
    @classmethod
    def _split_proxies(cls, v):
        import ipaddress
        if isinstance(v, str):
            v = v.split(",")
        nets = [p.strip() for p in v if p.strip()]
        for n in nets:
            if n == "*":
                raise ValueError("TRUSTED_PROXIES must list explicit proxies, '*' would let anyone fake their IP")
            ipaddress.ip_network(n, strict=False)  # a typo fails at start-up, not silently
        return nets

    @field_validator("JWT_ALGORITHM")
    @classmethod
    def _hmac_only(cls, v: str) -> str:
        # the secret is a shared key: only HMAC algorithms make sense (never "none" or an asymmetric alg)
        if v not in ("HS256", "HS384", "HS512"):
            raise ValueError("JWT_ALGORITHM must be HS256, HS384 or HS512")
        return v

    @model_validator(mode="after")
    def _strong_secret(self):
        if not self.DEBUG and (len(self.JWT_SECRET) < 32 or self.JWT_SECRET == "change-me"):
            raise ValueError("JWT_SECRET must be at least 32 chars outside DEBUG")
        if not self.DEBUG and len(self.BAN_HASH_SECRET) < 32:
            raise ValueError("BAN_HASH_SECRET must be at least 32 chars outside DEBUG")
        if not self.BAN_HASH_SECRET:
            self.BAN_HASH_SECRET = "dev-only-ban-hash-secret"  # DEBUG / tests
        if self.PUBLIC_URL.startswith("https://"):
            self.COOKIE_SECURE = True  # a site served over HTTPS never sends the session over plain HTTP
        return self

    @property
    def public_origin(self) -> str:
        return self.PUBLIC_URL.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
