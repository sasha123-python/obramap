"""admin.html (Denuncias y sanciones) & user reporting schemas."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field

from app.schemas.job import JobPhotoOut, clean_text

ReasonKey = Literal["no_payment", "no_show", "bad_work", "abusive", "spam_scam", "other"]
TargetType = Literal["profile", "chat", "job"]
ReportStatus = Literal["open", "resolved", "dismissed"]


def _clean_reason(v: str) -> str:
    """Reason text of a report or an admin action: cleaned, and still at least 5 characters after cleaning."""
    v = clean_text(v)
    if len(v) < 5:
        raise ValueError("Explica el motivo (mínimo 5 caracteres)")
    return v


ReasonComment = Annotated[str, AfterValidator(_clean_reason)]


class ReportCreateIn(BaseModel):
    target_type: TargetType
    target_id: int = Field(ge=1)
    reason: ReasonKey
    comment: ReasonComment = Field(min_length=5, max_length=1000)


class Party(BaseModel):
    id: int
    name: str
    email: str
    role: str
    warnings_count: int = 0
    banned_at: datetime | None = None
    ban_reason: str | None = None


class WarningOut(BaseModel):
    id: int
    user_id: int
    reason: str
    reason_label: str
    comment: str
    admin_email: str
    report_id: int | None = None
    created_at: datetime
    revoked_at: datetime | None = None
    revoke_comment: str | None = None


class ReportRow(BaseModel):
    id: int
    target_type: TargetType
    conversation_id: int | None = None
    job_id: int | None = None
    job_title: str | None = None
    reason: str
    reason_label: str
    comment: str
    status: ReportStatus
    reporter: Party
    reported_user: Party
    created_at: datetime
    resolved_at: datetime | None = None


class AdminStats(BaseModel):
    open_reports: int
    warned_users: int
    banned_users: int


class ReportList(BaseModel):
    stats: AdminStats
    items: list[ReportRow]


class JournalItem(BaseModel):
    id: int
    at: datetime
    admin_email: str
    action: str
    target_user_id: int | None = None
    target_user_email: str | None = None
    report_id: int | None = None
    reason: str | None = None
    comment: str | None = None


class ReportDetail(BaseModel):
    row: ReportRow
    warnings: list[WarningOut]
    has_chat: bool
    journal: list[JournalItem]
    needs_password: bool
    job_photos: list[JobPhotoOut] = []


class UserRow(BaseModel):
    id: int
    name: str
    email: str
    role: str
    email_verified: bool
    warnings_count: int
    banned_at: datetime | None = None
    ban_reason: str | None = None
    created_at: datetime
    open_reports_count: int = 0


class UserDetail(BaseModel):
    user: UserRow
    warnings: list[WarningOut]
    reports: list[ReportRow]
    journal: list[JournalItem]
    needs_password: bool


class ChatMessage(BaseModel):
    id: int
    at: datetime
    side: Literal["client", "contractor", "system"]
    sender: str
    kind: str
    body: str
    photo_url: str | None = None
    price_cents: int | None = None


class WarnIn(BaseModel):
    reason: ReasonKey
    comment: ReasonComment = Field(min_length=5, max_length=2000)
    report_id: int | None = Field(default=None, ge=1)


class RevokeWarningIn(BaseModel):
    comment: ReasonComment = Field(min_length=5, max_length=2000)


class BanIn(BaseModel):
    reason: ReasonKey
    comment: ReasonComment = Field(min_length=5, max_length=2000)
    report_id: int | None = Field(default=None, ge=1)
    password: str | None = Field(default=None, max_length=128)
    confirm: str | None = Field(default=None, max_length=20)


class UnbanIn(BaseModel):
    comment: ReasonComment = Field(min_length=5, max_length=2000)
    password: str | None = Field(default=None, max_length=128)
    confirm: str | None = Field(default=None, max_length=20)


class DismissIn(BaseModel):
    comment: ReasonComment = Field(min_length=5, max_length=2000)


class DailyStatPoint(BaseModel):
    day: str
    new_clients: int = 0
    new_contractors: int = 0
    new_jobs: int = 0
    new_chats: int = 0
    new_reports: int = 0
    new_bans: int = 0


class TopCountItem(BaseModel):
    name: str
    count: int


class StatsTotals(BaseModel):
    new_clients: int = 0
    new_contractors: int = 0
    new_users: int = 0
    new_jobs: int = 0
    new_chats: int = 0
    new_reports: int = 0
    new_bans: int = 0


class PlatformStatsOut(BaseModel):
    days: int
    totals: StatsTotals
    series: list[DailyStatPoint]
    top_categories: list[TopCountItem]
    top_districts: list[TopCountItem]
    last_computed_at: datetime | None = None
