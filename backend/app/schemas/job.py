import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.job import Category

CategoryStr = Literal[tuple(c.value for c in Category)]  # single source: the Category enum

_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(v: str, single_line: bool = False) -> str:
    """Strip and drop control characters; single-line fields also lose CR/LF/TAB."""
    v = _CTRL.sub("", v)
    if single_line:
        v = " ".join(v.split())
    return v.strip()


JobStatusStr = Literal["open", "in_progress", "completed", "expired", "cancelled"]


class _Loc(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)

    @model_validator(mode="after")
    def _bcn(self):
        from app.services.geo import in_barcelona

        if self.lat is not None and self.lng is not None and not in_barcelona(self.lat, self.lng):
            raise ValueError("La ubicación debe estar en el área de Barcelona")
        return self


class JobCreate(_Loc):
    title: str = Field(min_length=5, max_length=120)
    description: str = Field(min_length=10, max_length=4000)
    category: CategoryStr
    budget_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    address: str = Field(min_length=3, max_length=255)
    district: str | None = Field(default=None, max_length=80)
    contact_phone: str | None = Field(default=None, max_length=30, pattern=r"^[0-9+ ()-]*$")

    @field_validator("title", "description", "address", "district")
    @classmethod
    def _strip(cls, v: str | None, info) -> str | None:
        return clean_text(v, single_line=info.field_name != "description") if v is not None else None


class JobUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=5, max_length=120)
    description: str | None = Field(default=None, min_length=10, max_length=4000)
    category: CategoryStr | None = None
    budget_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    address: str | None = Field(default=None, min_length=3, max_length=255)
    district: str | None = Field(default=None, max_length=80)
    lat: float | None = None
    lng: float | None = None
    contact_phone: str | None = Field(default=None, max_length=30, pattern=r"^[0-9+ ()-]*$")

    @model_validator(mode="after")
    def _pair(self):
        for f in ("title", "description", "category", "address"):
            if f in self.model_fields_set and getattr(self, f) is None:
                raise ValueError(f"{f} no puede ser null")
        for f in ("title", "description", "address", "district"):
            if getattr(self, f) is not None:
                setattr(self, f, clean_text(getattr(self, f), single_line=f != "description"))
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat y lng van juntos")
        if self.lat is not None:
            _Loc(lat=self.lat, lng=self.lng)
        return self


class JobPhotoOut(BaseModel):
    id: int
    url: str
    thumb_url: str
    position: int = 0


class JobPhotoOrderIn(BaseModel):
    photo_ids: list[int] = Field(min_length=1, max_length=10)


class JobOut(BaseModel):
    """Public view: approximate location (~100 m), no address/contacts."""

    id: int
    title: str
    description: str
    category: CategoryStr
    budget_cents: int | None
    district: str | None
    lat: float
    lng: float
    status: JobStatusStr
    owner_id: int
    owner_name: str
    created_at: datetime
    expires_at: datetime
    work_done_at: datetime | None = None
    distance_km: float | None = None
    quotes_count: int = 0
    photos: list[JobPhotoOut] = []


class JobOwnerOut(JobOut):
    address: str
    contact_phone: str | None


class JobContact(BaseModel):
    name: str
    email: str
    phone: str | None
    address: str
