from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.core.messages import ERRORS

RoleStr = Literal["client", "contractor"]
LangStr = Literal["es", "en", "ru", "ca"]


class _EmailNorm(BaseModel):
    @field_validator("email", mode="after", check_fields=False)
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.strip().lower()


def _clean_name(v):
    from app.schemas.job import clean_text

    if v is None:
        return v
    v = clean_text(v, single_line=True)  # no NUL/control chars (NUL also crashes PostgreSQL text)
    if len(v) < 2:
        raise ValueError("El nombre es demasiado corto")
    return v


class RegisterIn(_EmailNorm):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(min_length=2, max_length=80)
    role: RoleStr = "client"
    accept_terms: bool = Field(default=False, validate_default=True)  # 18+ and Términos + Privacidad: required
    newsletter: bool = False  # optional, off by default
    remember: bool = False  # «Recordarme»: 30-day cookie instead of a browser-session one
    lang: LangStr = "es"

    @field_validator("name")
    @classmethod
    def _clean_name_field(cls, v):
        return _clean_name(v)

    @field_validator("accept_terms")
    @classmethod
    def _terms(cls, v):
        if not v:
            raise ValueError(ERRORS["terms_required"])
        return v


class LoginIn(_EmailNorm):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    remember: bool = False


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    phone: str | None = Field(default=None, max_length=30, pattern=r"^[0-9+ ()-]*$")
    role: RoleStr | None = None
    notify_messages: bool | None = None
    notify_reminders: bool | None = None
    newsletter: bool | None = None
    lang: LangStr | None = None

    @field_validator("name")
    @classmethod
    def _clean_name_field(cls, v):
        return _clean_name(v)

    @model_validator(mode="after")
    def _no_null(self):
        for f in ("name", "role", "notify_messages", "notify_reminders", "newsletter", "lang"):
            if f in self.model_fields_set and getattr(self, f) is None:
                raise ValueError(f"{f} no puede ser null")
        return self


class WarningBrief(BaseModel):
    id: int
    reason: str
    reason_label: str
    comment: str
    created_at: datetime


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: EmailStr
    name: str
    role: RoleStr
    phone: str | None = None
    has_password: bool = False
    has_google: bool = False
    notify_messages: bool = True
    notify_reminders: bool = True
    newsletter: bool = False
    email_verified: bool = False
    pending_email: str | None = None  # new address waiting for its confirmation link
    is_admin: bool = False  # shows the «Admin» link; every admin endpoint checks again
    warnings_count: int = 0
    active_warnings: list[WarningBrief] = Field(default_factory=list)
    lang: LangStr = "es"

    @classmethod
    def of(cls, u, warnings: list | None = None) -> "UserOut":
        from app.core.deps import is_admin
        from app.models.moderation import REPORT_REASONS

        items = [
            WarningBrief(
                id=w.id,
                reason=w.reason,
                reason_label=REPORT_REASONS.get(w.reason, w.reason),
                comment=w.comment,
                created_at=w.created_at,
            )
            for w in (warnings or [])
        ]
        return cls(
            id=u.id,
            email=u.email,
            name=u.name,
            role=u.role.value,
            phone=u.phone,
            has_password=u.password_hash is not None,
            has_google=u.google_sub is not None,
            notify_messages=u.notify_messages,
            notify_reminders=u.notify_reminders,
            newsletter=u.newsletter,
            email_verified=u.email_verified_at is not None,
            pending_email=u.pending_email,
            is_admin=is_admin(u),
            warnings_count=u.warnings_count or 0,
            active_warnings=items,
            lang=getattr(u, "lang", None) or "es",
        )


class EmailChangeIn(_EmailNorm):
    email: EmailStr
    password: str | None = Field(default=None, max_length=128)
    confirm: str | None = Field(default=None, max_length=20)  # Google-only accounts type CONFIRMAR
