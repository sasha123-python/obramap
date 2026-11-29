"""admin.html (disputes): list rows, detail, chat, journal, resolution input."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

DisputeKind = Literal["internal", "chargeback"]
# open: waiting for the admin · waiting_stripe: chargeback open at the bank / Stripe
# resolved_client / resolved_pro: decided (by the admin, or a chargeback lost / won) · closed: chargeback won,
# the deal simply continues
DisputeState = Literal["open", "waiting_stripe", "resolved_client", "resolved_pro", "closed"]


class Party(BaseModel):
    id: int
    name: str
    email: str


class DisputeRow(BaseModel):
    payment_id: int
    job_id: int
    job_title: str
    kind: DisputeKind
    state: DisputeState
    client: Party
    contractor: Party
    amount_cents: int
    fee_cents: int
    payout_cents: int
    currency: str
    payment_status: str
    transfer_state: Literal["none", "requested", "done", "reversed"]
    refund_requested: bool
    reason: str | None = None              # client's reason (internal) or the bank's reason code (chargeback)
    opened_at: datetime | None = None
    resolved_at: datetime | None = None
    resolution: Literal["refund", "release"] | None = None
    stripe_dispute_status: str | None = None
    stripe_due_by: datetime | None = None  # evidence deadline
    days_left: int | None = None


class Stats(BaseModel):
    open: int
    blocked_cents: int     # money frozen in open disputes (held + chargeback)
    resolved_30d: int


class DisputeList(BaseModel):
    stats: Stats
    items: list[DisputeRow]


class TimelineItem(BaseModel):
    at: datetime
    kind: Literal["job", "quote", "checkout", "stripe", "done", "dispute", "resolved", "transfer", "admin"]
    text: str


class Split(BaseModel):
    """Exact money of one decision, cents. stripe_fee_cents None = not known yet (Stripe still settling)."""
    client_gets_cents: int
    contractor_gets_cents: int
    contractor_returns_cents: int   # reversal of a transfer already paid out
    platform_keeps_cents: int       # platform fee minus Stripe's fee (negative: the platform loses money)
    stripe_fee_cents: int | None
    stripe_fee_payer: str = "ObraMap"


class Actions(BaseModel):
    refund: bool
    release: bool
    blocked_reason: str | None = None


class ChargebackInfo(BaseModel):
    dispute_id: str
    status: str | None
    reason: str | None
    due_by: datetime | None
    dashboard_url: str
    outcome: Literal["won", "lost"] | None = None
    reversal: Literal["done", "partial", "failed", "not_needed"] | None = None  # after a lost chargeback


class JournalItem(BaseModel):
    id: int
    at: datetime
    admin_email: str
    action: str
    payment_id: int | None
    amount_cents: int | None
    comment: str | None


class DisputeDetail(BaseModel):
    row: DisputeRow
    timeline: list[TimelineItem]
    actions: Actions
    preview: dict[Literal["refund", "release"], Split]
    chargeback: ChargebackInfo | None = None
    payment_dashboard_url: str | None = None
    journal: list[JournalItem]
    needs_password: bool  # False → Google-only admin types CONFIRMAR


class ChatMessage(BaseModel):
    id: int
    at: datetime
    side: Literal["client", "contractor", "system"]
    sender: str
    kind: str
    body: str
    photo_url: str | None = None
    price_cents: int | None = None


class ResolveIn(BaseModel):
    action: Literal["refund", "release"]
    comment: str = Field(min_length=10, max_length=2000)  # the decision, sent to both parties
    password: str | None = Field(default=None, max_length=128)
    confirm: str | None = Field(default=None, max_length=20)

    @field_validator("comment")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 10:
            raise ValueError("Explica la decisión (mínimo 10 caracteres)")
        return v
