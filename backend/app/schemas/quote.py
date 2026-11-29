from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.core.config import settings


def min_price_text() -> str:
    return f"{settings.MIN_PAYMENT_CENTS / 100:.2f}".replace(".", ",") + " €"


def check_min_price(v: int) -> int:
    """Shared by proposals and chat proposal templates (one rule, one place)."""
    if v < settings.MIN_PAYMENT_CENTS:
        raise ValueError(f"El precio mínimo es {min_price_text()}")
    return v


class QuoteIn(BaseModel):
    price_cents: int = Field(le=100_000_000)  # ≥ settings.MIN_PAYMENT_CENTS (20 €)
    days: int | None = Field(default=None, ge=1, le=365)
    message: str = Field(min_length=10, max_length=2000)

    _min_price = field_validator("price_cents")(check_min_price)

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
