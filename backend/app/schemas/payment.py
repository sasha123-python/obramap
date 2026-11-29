from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class PaymentOut(BaseModel):
    id: int
    job_id: int
    job_title: str
    job_status: str
    contractor_id: int
    amount_cents: int
    fee_cents: int
    payout_cents: int
    currency: str
    status: Literal["pending", "held", "released", "refunded", "failed", "cancelled", "disputed"]
    releasing: bool   # transfer requested, waiting for the webhook
    refunding: bool   # refund requested, waiting for the webhook
    work_done: bool   # the contractor marked the work as finished
    dispute_open: bool = False          # in-app dispute: frozen until an admin resolves it
    dispute_reason: str | None = None
    dispute_resolution: Literal["refund", "release"] | None = None
    transfer_error: str | None = None   # last transfer attempt failed (money still held, retry possible)
    auto_confirm_at: datetime | None = None  # when the work will be confirmed automatically
    created_at: datetime
    updated_at: datetime


class AdminPaymentOut(PaymentOut):
    client_id: int
    dispute_opened_at: datetime | None = None
    stripe_dispute_status: str | None = None  # bank chargeback: needs_response, under_review, won, lost…


class DisputeIn(BaseModel):
    reason: str = Field(min_length=5, max_length=2000)

    @field_validator("reason")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()


class ResolveIn(BaseModel):
    action: Literal["refund", "release"]


class RedirectOut(BaseModel):
    url: str


class ConnectStatus(BaseModel):
    has_account: bool
    ready: bool
