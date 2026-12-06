from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin


class GeocodeCache(TimestampMixin, Base):
    """Nominatim results keyed by normalized query, so repeated searches never hit the network."""

    __tablename__ = "geocode_cache"

    query: Mapped[str] = mapped_column(String(200), primary_key=True)
    results: Mapped[list] = mapped_column(JSON)
