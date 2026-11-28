from geoalchemy2 import Geography
from sqlalchemy import ARRAY, JSON, Boolean, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, TimestampMixin


class ContractorProfile(TimestampMixin, Base):
    __tablename__ = "contractor_profiles"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    headline: Mapped[str] = mapped_column(String(120), default="")
    bio: Mapped[str] = mapped_column(Text, default="")
    categories: Mapped[list[str]] = mapped_column(ARRAY(String(20)), default=list)
    base_address: Mapped[str] = mapped_column(String(255))
    district: Mapped[str | None] = mapped_column(String(80))
    base_location = mapped_column(Geography(geometry_type="POINT", srid=4326, spatial_index=True), nullable=False)
    service_radius_km: Mapped[int] = mapped_column(Integer, default=10)
    hourly_rate_cents: Mapped[int | None] = mapped_column(Integer)
    years_experience: Mapped[int | None] = mapped_column(Integer)
    photos: Mapped[list[str]] = mapped_column(JSON, default=list)
    rating_avg: Mapped[float] = mapped_column(Float, default=0.0)
    rating_count: Mapped[int] = mapped_column(Integer, default=0)
    jobs_completed: Mapped[int] = mapped_column(Integer, default=0)
    # Stripe Connect (Express) — filled in by the payments stage
    stripe_account_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    payouts_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_reply: Mapped[str | None] = mapped_column(Text)  # sent once when a client writes first

    user = relationship("User", lazy="joined")
