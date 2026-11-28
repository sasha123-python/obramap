from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class QuoteIn(BaseModel):
    price_cents: int = Field(ge=50, le=100_000_000)  # Stripe minimum charge is 0,50 €
    days: int | None = Field(default=None, ge=1, le=365)
    message: str = Field(min_length=10, max_length=2000)

    @field_validator("message")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()


class QuoteOut(BaseModel):
    id: int
    job_id: int
    job_title: str
    job_status: str
    contractor_id: int
    contractor_name: str
    contractor_rating: float = 0
    contractor_reviews: int = 0
    price_cents: int
    days: int | None
    message: str
    status: Literal["pending", "accepted", "rejected", "withdrawn"]
    created_at: datetime
