import enum
from datetime import datetime

from sqlalchemy import DDL, CheckConstraint, DateTime, Enum, ForeignKey, Integer, String, Text, event, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, TimestampMixin


class PaymentStatus(str, enum.Enum):
    pending = "pending"      # Checkout created, client has not paid yet
    held = "held"            # paid; money sits in the platform balance until the client confirms
    released = "released"    # transfer to contractor created (amount - fee)
    refunded = "refunded"    # refunded to the client (job cancelled)
    failed = "failed"        # async payment failed
    cancelled = "cancelled"  # checkout expired / abandoned
    disputed = "disputed"    # bank chargeback open (charge.dispute.created): no transfer until Stripe closes it


class Payment(TimestampMixin, Base):
    """One payment per job. Money only as integer cents. Status changes only in the Stripe webhook."""
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="RESTRICT"), unique=True)
    quote_id: Mapped[int] = mapped_column(ForeignKey("quotes.id", ondelete="RESTRICT"))
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    amount_cents: Mapped[int] = mapped_column(Integer)
    fee_cents: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[PaymentStatus] = mapped_column(Enum(PaymentStatus, name="payment_status"),
                                                  default=PaymentStatus.pending)
    checkout_session_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    payment_intent_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    charge_id: Mapped[str | None] = mapped_column(String(255))
    transfer_id: Mapped[str | None] = mapped_column(String(255))
    refund_id: Mapped[str | None] = mapped_column(String(255))
    # transfer retries: a definitive Stripe error is cached under its idempotency key → next try uses a new one
    transfer_attempt: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    transfer_error: Mapped[str | None] = mapped_column(String(255))  # last failed transfer (shown to the client)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # transfer.created received
    # in-app dispute ("Abrir disputa"): freezes confirm/cancel/auto-confirm until an admin resolves it
    dispute_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispute_reason: Mapped[str | None] = mapped_column(Text)
    dispute_resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispute_resolution: Mapped[str | None] = mapped_column(String(20))  # refund | release
    # bank chargeback (Stripe Dispute object)
    stripe_dispute_id: Mapped[str | None] = mapped_column(String(255))
    stripe_dispute_status: Mapped[str | None] = mapped_column(String(40))
    stripe_dispute_reason: Mapped[str | None] = mapped_column(String(40))
    stripe_dispute_due_by: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # evidence deadline
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())

    job = relationship("Job", lazy="joined")

    @property
    def payout_cents(self) -> int:
        return self.amount_cents - self.fee_cents

    @property
    def dispute_open(self) -> bool:
        return self.dispute_opened_at is not None and self.dispute_resolved_at is None

    __table_args__ = (
        CheckConstraint("amount_cents > 0", name="amount_positive"),
        CheckConstraint("fee_cents >= 0 AND fee_cents < amount_cents", name="fee_valid"),
    )


class StripeEvent(Base):
    """Processed webhook event ids → idempotency (Stripe may deliver an event more than once)."""
    __tablename__ = "stripe_events"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    type: Mapped[str] = mapped_column(String(100))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # which payment the handler touched (admin timeline); NULL for foreign / unrelated events
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id", ondelete="SET NULL"), index=True)


class AdminAction(Base):
    """Append-only admin journal (who, what, when, amount, comment). A DB trigger (migration 0014) refuses
    UPDATE and DELETE, so not even the app can rewrite it."""
    __tablename__ = "admin_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    admin_email: Mapped[str] = mapped_column(String(254))  # as it was at that moment
    action: Mapped[str] = mapped_column(String(30))        # refund | release | view_chat
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id", ondelete="RESTRICT"), index=True)
    amount_cents: Mapped[int | None] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# the same SQL runs in migration 0014 and in create_all (tests)
ADMIN_ACTIONS_IMMUTABLE = [
    """CREATE OR REPLACE FUNCTION admin_actions_immutable() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'admin_actions is append-only'; END $$ LANGUAGE plpgsql""",
    """CREATE TRIGGER admin_actions_no_change BEFORE UPDATE OR DELETE ON admin_actions
FOR EACH ROW EXECUTE FUNCTION admin_actions_immutable()""",
]
for _sql in ADMIN_ACTIONS_IMMUTABLE:
    event.listen(AdminAction.__table__, "after_create", DDL(_sql))
