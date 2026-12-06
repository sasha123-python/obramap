"""Moderation models: user reports, warnings (3 → auto permanent ban), append-only admin journal."""

from datetime import datetime

from sqlalchemy import DDL, DateTime, ForeignKey, Integer, String, Text, event, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, TimestampMixin

REPORT_REASONS: dict[str, str] = {
    "no_payment": "No pagó",
    "no_show": "No se presentó",
    "bad_work": "Trabajo mal hecho",
    "abusive": "Trato abusivo",
    "spam_scam": "Spam o estafa",
    "other": "Otro",
}


class Report(TimestampMixin, Base):
    """Abuse/incident report from a profile, chat, or job listing → admin queue."""

    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    reporter_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    reported_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    target_type: Mapped[str] = mapped_column(String(20))  # profile | chat | job
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversations.id", ondelete="SET NULL"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), index=True)
    reason: Mapped[str] = mapped_column(String(30))
    comment: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(
        String(20), default="open", server_default="open", index=True
    )  # open | resolved | dismissed
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    reporter = relationship("User", foreign_keys=[reporter_id], lazy="joined")
    reported_user = relationship("User", foreign_keys=[reported_user_id], lazy="joined")
    job = relationship("Job", lazy="joined")


class UserWarning(Base):
    """Formal warning issued by an admin. 3 active (non-revoked) warnings trigger automatic permanent ban."""

    __tablename__ = "user_warnings"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    report_id: Mapped[int | None] = mapped_column(ForeignKey("reports.id", ondelete="SET NULL"), index=True)
    reason: Mapped[str] = mapped_column(String(30))
    comment: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    revoke_comment: Mapped[str | None] = mapped_column(Text)

    admin = relationship("User", foreign_keys=[admin_id], lazy="joined")


class AdminAction(Base):
    """Append-only admin journal (who, what, when, target user, report, reason, comment).
    A DB trigger refuses UPDATE and DELETE, so not even the app can rewrite it."""

    __tablename__ = "admin_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    admin_email: Mapped[str] = mapped_column(String(254))  # as it was at that moment
    action: Mapped[str] = mapped_column(String(30))  # warn | unwarn | ban | unban | dismiss_report | view_chat
    target_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    # plain id, no FK: reports are deleted after MODERATION_RETENTION_DAYS, and an ON DELETE SET NULL would be
    # an UPDATE the immutability trigger refuses. The journal keeps the historical number.
    report_id: Mapped[int | None] = mapped_column(Integer, index=True)
    reason: Mapped[str | None] = mapped_column(String(40))
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


ADMIN_ACTIONS_IMMUTABLE = [
    """CREATE OR REPLACE FUNCTION admin_actions_immutable() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'admin_actions is append-only'; END $$ LANGUAGE plpgsql""",
    """CREATE TRIGGER admin_actions_no_change BEFORE UPDATE OR DELETE ON admin_actions
FOR EACH ROW EXECUTE FUNCTION admin_actions_immutable()""",
]
for _sql in ADMIN_ACTIONS_IMMUTABLE:
    event.listen(AdminAction.__table__, "after_create", DDL(_sql))
