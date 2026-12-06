"""Import every model here so Alembic autogenerate and tests see the full metadata."""

# ruff: noqa: F401  (the imports register the tables; nothing here is used directly)
from app.core.db import Base
from app.models.user import ConsentLog, EmailToken, RevokedToken, Role, User
from app.models.job import Category, Job, JobPhoto, JobStatus
from app.models.geocode_cache import GeocodeCache
from app.models.contractor_profile import ContractorProfile
from app.models.quote import Quote, QuoteStatus
from app.models.moderation import AdminAction, Report, UserWarning
from app.models.review import Review
from app.models.conversation import (
    ChatReminder,
    Conversation,
    Message,
    MessageKind,
    OfferTemplate,
    RequestStatus,
    SavedReply,
)
from app.models.favorite import Favorite
from app.models.stats import DailyStat
