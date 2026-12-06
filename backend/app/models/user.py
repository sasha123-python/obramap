import enum
from datetime import datetime

from sqlalchemy import ARRAY, Boolean, DateTime, Enum, ForeignKey, Integer, String, Text, func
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
    # email ownership: NULL until the link in the verification mail is opened (Google accounts: at sign-up).
    # Unverified accounts may browse but not publish, chat, quote or pay (deps.require_verified).
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # «Cambiar email»: the new address waits here until its link is opened; the old one keeps working
    pending_email: Mapped[str | None] = mapped_column(String(254))
    # moderation: 3 active warnings → automatic permanent ban; data is retained as evidence
    warnings_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    banned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ban_reason: Mapped[str | None] = mapped_column(Text)
    # security.ban_email_hash of the address the account had when banned (the address itself is anonymised)
    banned_email_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    # preferred UI and email language: es | en | ru | ca
    lang: Mapped[str] = mapped_column(String(5), default="es", server_default="es")

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None

    @property
    def is_banned(self) -> bool:
        return self.banned_at is not None


class EmailToken(Base):
    """One-time email link (verify the sign-up address or a new address). Only the SHA-256 of the token is
    stored; the token itself exists only in the mail. Rows double as the resend log (rate limit)."""

    __tablename__ = "email_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    purpose: Mapped[str] = mapped_column(String(10))  # verify | change
    email: Mapped[str] = mapped_column(String(254))  # the address the link was sent to
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # cross-device sign-in: SHA-256 of the one-time pending_token returned to the registering tab
    claim_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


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
