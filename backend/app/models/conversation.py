"""Messenger: one conversation per (client, contractor, job-or-none); messages; abuse reports."""
import enum
from datetime import datetime

from sqlalchemy import (Boolean, DateTime, Enum, ForeignKey, Index, Integer, String, Text, func, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, TimestampMixin


class RequestStatus(str, enum.Enum):
    none = "none"          # the contractor started the chat: nothing to accept
    pending = "pending"    # the client wrote first: the contractor accepts or declines the request
    accepted = "accepted"
    declined = "declined"


class MessageKind(str, enum.Enum):
    text = "text"
    photo = "photo"
    quote = "quote"     # proposal card backed by an existing Quote row
    system = "system"   # status change written by the server (sender_id is NULL)
    info_request = "info_request"  # contractor asks for photos / measurements (checklist in body)


class Conversation(TimestampMixin, Base):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), index=True)
    initiator_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    request_status: Mapped[RequestStatus] = mapped_column(Enum(RequestStatus, name="chat_request_status"),
                                                          default=RequestStatus.none)
    last_message_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # last message id each side has read → "leído" ticks and unread counters
    client_last_read: Mapped[int] = mapped_column(Integer, default=0)
    contractor_last_read: Mapped[int] = mapped_column(Integer, default=0)
    # offline email throttle (max one mail per 15 min per conversation and recipient)
    client_emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    contractor_emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    blocked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # per-side archive; a new message from the other side brings the chat back to the inbox
    client_archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    contractor_archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    client = relationship("User", foreign_keys=[client_id], lazy="joined")
    contractor = relationship("User", foreign_keys=[contractor_id], lazy="joined")
    job = relationship("Job", lazy="joined")

    __table_args__ = (
        # NULL job ids must collide too, so the index uses COALESCE
        Index("uq_conversations_pair_job", "client_id", "contractor_id", text("COALESCE(job_id, 0)"), unique=True),
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    sender_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[MessageKind] = mapped_column(Enum(MessageKind, name="message_kind"), default=MessageKind.text)
    body: Mapped[str] = mapped_column(Text, default="")
    photo: Mapped[str | None] = mapped_column(String(64))
    quote_id: Mapped[int | None] = mapped_column(ForeignKey("quotes.id", ondelete="SET NULL"))
    contact_warning: Mapped[bool] = mapped_column(Boolean, default=False)
    is_auto: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # auto-reply
    # info_request: {"items": [keys], "note": str | None, "answers": dict | None}
    meta: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    quote = relationship("Quote", lazy="joined")

    __table_args__ = (Index("ix_messages_conversation_id_id", "conversation_id", "id"),)


class ChatReport(TimestampMixin, Base):
    __tablename__ = "chat_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    reporter_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    reason: Mapped[str] = mapped_column(String(500))


class SavedReply(TimestampMixin, Base):
    """Quick replies: personal snippets inserted into the composer (max 100 per user)."""
    __tablename__ = "saved_replies"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(String(1000))


class OfferTemplate(TimestampMixin, Base):
    """Contractor's reusable proposal (price, days, what is included)."""
    __tablename__ = "offer_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(80))
    price_cents: Mapped[int] = mapped_column(Integer)
    days: Mapped[int | None] = mapped_column(Integer)
    message: Mapped[str] = mapped_column(Text)


class ChatReminder(Base):
    """Reminders already sent (key like 'quote:12' / 'confirm:7') → each one goes out once."""
    __tablename__ = "chat_reminders"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
