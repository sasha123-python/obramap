from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

RoleStr = Literal["client", "contractor"]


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

    @field_validator("name")
    @classmethod
    def _clean_name_field(cls, v):
        return _clean_name(v)


class LoginIn(_EmailNorm):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    phone: str | None = Field(default=None, max_length=30, pattern=r"^[0-9+ ()-]*$")
    role: RoleStr | None = None

    @field_validator("name")
    @classmethod
    def _clean_name_field(cls, v):
        return _clean_name(v)

    @model_validator(mode="after")
    def _no_null(self):
        for f in ("name", "role"):
            if f in self.model_fields_set and getattr(self, f) is None:
                raise ValueError(f"{f} no puede ser null")
        return self


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: EmailStr
    name: str
    role: RoleStr
    phone: str | None = None
    has_password: bool = False
    has_google: bool = False

    @classmethod
    def of(cls, u) -> "UserOut":
        return cls(
            id=u.id, email=u.email, name=u.name, role=u.role.value, phone=u.phone,
            has_password=u.password_hash is not None, has_google=u.google_sub is not None,
        )
