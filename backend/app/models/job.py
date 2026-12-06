import enum
from datetime import datetime

from geoalchemy2 import Geography
from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, TimestampMixin


class Category(str, enum.Enum):
    renovation = "renovation"
    electrical = "electrical"
    plumbing = "plumbing"
    painting = "painting"
    carpentry = "carpentry"
    tiling = "tiling"
    roofing = "roofing"
    demolition = "demolition"
    other = "other"


class JobStatus(str, enum.Enum):
    open = "open"
    in_progress = "in_progress"
    completed = "completed"
    expired = "expired"
    cancelled = "cancelled"


class Job(TimestampMixin, Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    category: Mapped[Category] = mapped_column(Enum(Category, name="category"))
    budget_cents: Mapped[int | None] = mapped_column(Integer)
    address: Mapped[str] = mapped_column(String(255))
    district: Mapped[str | None] = mapped_column(String(80))
    location = mapped_column(Geography(geometry_type="POINT", srid=4326, spatial_index=True), nullable=False)
    contact_phone: Mapped[str | None] = mapped_column(String(30))
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus, name="job_status"), default=JobStatus.open)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    work_done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # contractor says "done"

    owner = relationship("User", lazy="joined")
    photos = relationship(
        "JobPhoto",
        back_populates="job",
        order_by="JobPhoto.position, JobPhoto.id",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    __table_args__ = (Index("ix_jobs_status_expires", "status", "expires_at"),)


class JobPhoto(TimestampMixin, Base):
    __tablename__ = "job_photos"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(120), unique=True)
    thumb_filename: Mapped[str] = mapped_column(String(120), unique=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    job = relationship("Job", back_populates="photos")
