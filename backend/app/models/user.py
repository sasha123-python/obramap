import enum
from datetime import datetime

from sqlalchemy import ARRAY, Boolean, DateTime, Enum, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin


class Role(str, enum.Enum):
    client = "client"
    contractor = "contractor"


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    google_sub: Mapped[str | None] = mapped_column(String(64), unique=True)
    role: Mapped[Role] = mapped_column(Enum(Role, name="user_role"), default=Role.client)
    phone: Mapped[str | None] = mapped_column(String(30))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # RGPD: which Términos + Privacidad version was accepted at sign-up, optional news, email settings
    terms_version: Mapped[str | None] = mapped_column(String(20))
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    newsletter: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    notify_messages: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    notify_reminders: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # anonymised, never logs in
    # JWT revocation: every token carries "tv"; bumping it kills all sessions (logout-all, password, deletion)
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class RevokedToken(Base):
    """Single-session logout: the token's jti is refused until the token would have expired anyway."""
    __tablename__ = "revoked_tokens"

    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ConsentLog(Base):
    """Proof of cookie consent (RGPD art. 7.1) for logged-in users. IP without its last octet.
    Kept CONSENT_LOG_RETENTION_DAYS; on account deletion user_id becomes NULL (the proof stays anonymous)."""
    __tablename__ = "consent_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    policy_version: Mapped[str] = mapped_column(String(20))
    categories: Mapped[list[str]] = mapped_column(ARRAY(String(20)), default=list)
    consented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # when the visitor chose
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user_agent: Mapped[str | None] = mapped_column(String(255))
    ip_truncated: Mapped[str | None] = mapped_column(String(45))
