from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.job import CategoryStr, _Loc, clean_text


class ProfileIn(_Loc):
    headline: str = Field(default="", max_length=120)
    bio: str = Field(default="", max_length=3000)
    categories: list[CategoryStr] = Field(min_length=1, max_length=9)
    base_address: str = Field(min_length=3, max_length=255)
    district: str | None = Field(default=None, max_length=80)
    service_radius_km: int = Field(default=10, ge=1, le=50)
    hourly_rate_cents: int | None = Field(default=None, ge=0, le=1_000_000)
    years_experience: int | None = Field(default=None, ge=0, le=70)

    @field_validator("categories")
    @classmethod
    def _uniq(cls, v):
        return list(dict.fromkeys(v))

    @field_validator("headline", "bio", "base_address", "district")
    @classmethod
    def _clean(cls, v, info):
        # no NUL/control chars (NUL also crashes PostgreSQL text); only the bio keeps line breaks
        return clean_text(v, single_line=info.field_name != "bio") if v is not None else None


class ContractorOut(BaseModel):
    id: int  # = user id
    name: str
    headline: str
    bio: str
    categories: list[str]
    district: str | None
    lat: float
    lng: float
    service_radius_km: int
    hourly_rate_cents: int | None
    years_experience: int | None
    photos: list[str]
    rating_avg: float
    rating_count: int
    jobs_completed: int
    response_rate: int | None = None     # % of client chats answered within 24 h (last 90 days)
    response_hours: float | None = None  # average first-reply time
    distance_km: float | None = None
    is_available: bool = False
    available_until: datetime | None = None


class AvailabilityIn(BaseModel):
    available: bool


class ContractorMe(ContractorOut):
    base_address: str
