from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.job import clean_text
from app.schemas.quote import check_min_price

MAX_TEXT = 2000


class StartIn(BaseModel):
    """Client → contractor_id (+ optional own job_id). Contractor → job_id (the client is its owner)."""
    contractor_id: int | None = None
    job_id: int | None = None
    text: str | None = Field(default=None, max_length=MAX_TEXT)

    @field_validator("text")
    @classmethod
    def _clean(cls, v):
        return clean_text(v) or None if v is not None else None


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT)

    @field_validator("text")
    @classmethod
    def _clean(cls, v: str) -> str:
        v = clean_text(v)
        if not v:
            raise ValueError("El mensaje está vacío")
        return v


class ReadIn(BaseModel):
    last_id: int = Field(ge=0)


class RequestIn(BaseModel):
    accept: bool


class ReportIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _clean(cls, v: str) -> str:
        return clean_text(v)


class QuoteCard(BaseModel):
    id: int
    price_cents: int
    days: int | None
    message: str
    status: Literal["pending", "accepted", "rejected", "withdrawn"]


class InfoItem(BaseModel):
    key: str
    label: str


class InfoCard(BaseModel):
    """Structured info_request: checklist asked by the contractor + the client's answers."""
    items: list[InfoItem]
    note: str | None
    answered: bool
    answers: dict | None


class MessageOut(BaseModel):
    id: int
    conversation_id: int
    sender_id: int | None
    mine: bool
    kind: Literal["text", "photo", "quote", "system", "info_request"]
    text: str
    photo_url: str | None
    quote: QuoteCard | None
    info: InfoCard | None = None  # only for kind info_request
    contact_warning: bool
    is_auto: bool       # sent by the contractor's auto-reply
    read: bool          # my message was read by the other side
    created_at: datetime


class Party(BaseModel):
    id: int
    name: str
    role: Literal["client", "contractor"]
    avatar_url: str | None


class JobBrief(BaseModel):
    id: int
    title: str
    status: str
    category: str
    budget_cents: int | None


class ConversationOut(BaseModel):
    id: int
    my_role: Literal["client", "contractor"]
    other: Party
    job: JobBrief | None
    request_status: Literal["none", "pending", "accepted", "declined"]
    initiated_by_me: bool
    blocked: bool
    blocked_by_me: bool
    unread: int
    last_message: MessageOut | None
    last_message_at: datetime
    archived: bool              # archived by me
    has_offer: bool             # a proposal is waiting for the client's answer
    needs_action: bool          # something waits on me (answer request/offer, pay, confirm)
    other_online: bool
    other_last_seen: datetime | None


class ConversationDetail(ConversationOut):
    """Everything the chat header and the deal buttons need; all state comes from the DB."""
    other_last_read: int
    payment_status: str | None
    payment_amount_cents: int | None
    work_done: bool
    hired: bool                 # this contractor's quote is the accepted one
    quote_id: int | None        # this contractor's latest quote on the job
    quote_status: str | None
    can_quote: bool
    protected: bool             # paid inside ObraMap → no contact warning
    dispute_open: bool = False  # client opened an in-app dispute → deal frozen until an admin decides


class UnreadOut(BaseModel):
    unread: int


# ── chat tools ──
class ArchiveIn(BaseModel):
    archived: bool


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)

    @field_validator("text")
    @classmethod
    def _clean(cls, v: str) -> str:
        v = clean_text(v)
        if not v:
            raise ValueError("El texto está vacío")
        return v


class ReplyOut(BaseModel):
    id: int
    text: str


class RepliesOut(BaseModel):
    items: list[ReplyOut]
    suggestions: list[str]   # built-in examples, shown while the user has no own replies


class TemplateIn(BaseModel):
    title: str = Field(min_length=2, max_length=80)
    price_cents: int = Field(le=100_000_000)  # ≥ settings.MIN_PAYMENT_CENTS, see check_min_price
    days: int | None = Field(default=None, ge=1, le=365)
    message: str = Field(min_length=10, max_length=2000)

    _min_price = field_validator("price_cents")(check_min_price)

    @field_validator("title", "message")
    @classmethod
    def _clean(cls, v: str) -> str:
        return clean_text(v)


class TemplateOut(BaseModel):  # not TemplateIn: old templates under the current minimum must still list
    id: int
    title: str
    price_cents: int
    days: int | None
    message: str


class AutoReplyIO(BaseModel):
    text: str | None = Field(default=None, max_length=1000)

    @field_validator("text")
    @classmethod
    def _clean(cls, v):
        return (clean_text(v) or None) if v is not None else None


INFO_ITEMS = {
    "photos": "📷 Fotos de la zona",
    "size": "📐 Metros cuadrados aproximados",
    "floor": "🏢 Planta y si hay ascensor",
    "access": "🚗 Acceso y aparcamiento",
    "dates": "📅 Cuándo te gustaría empezar",
    "budget": "💶 Presupuesto aproximado",
}


class InfoRequestIn(BaseModel):
    items: list[Literal[tuple(INFO_ITEMS)]] = Field(min_length=1, max_length=len(INFO_ITEMS))
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def _clean(cls, v):
        return (clean_text(v) or None) if v is not None else None


class InfoAnswerIn(BaseModel):
    """Client's answers to an info_request (photos go through POST /{cid}/photos)."""
    size_m2: float | None = Field(default=None, gt=0, le=100000)
    floor: int | None = Field(default=None, ge=-5, le=200)
    elevator: bool | None = None
    access: str | None = Field(default=None, max_length=300)
    dates: str | None = Field(default=None, max_length=200)
    budget_cents: int | None = Field(default=None, ge=0, le=100_000_000)  # same cap as JobCreate
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("access", "dates", "note")
    @classmethod
    def _clean(cls, v):
        return (clean_text(v) or None) if v is not None else None

    @model_validator(mode="after")
    def _any(self):
        if all(v is None for v in self.model_dump().values()):
            raise ValueError("Responde al menos un dato")
        return self
